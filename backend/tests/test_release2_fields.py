import io

import pytest
from openpyxl import load_workbook

from app.schemas.listing import Listing
from app.services.listings import normalize_row
from app.services.exports import _build_catalog_workbook
from .conftest import bearer, register_user


@pytest.mark.parametrize('vat', [True, False, None])
def test_new_details_survive_api_serialization(vat):
    row = normalize_row({'id': '42', 'objectView': 'Коммерческая', 'area': 20,
                         'hasNds': vat, 'separateEntrance': False,
                         'hasBathroom': True, 'wallMaterial': 'Кирпич'})
    payload = Listing.model_validate(row).model_dump()
    assert payload['hasNds'] is vat
    assert payload['separateEntrance'] is False
    assert payload['hasBathroom'] is True
    assert payload['wallMaterial'] == 'Кирпич'


@pytest.mark.parametrize(('land','area','unit_price','area_unit'), [
    (True, 10, 100000, 'сотка'), (False, 1000, 1000, 'м²'),
    (True, 1000, 1000, 'м²'),
])
def test_workbook_units_match_square_metre_headers(land, area, unit_price, area_unit):
    content, _ = _build_catalog_workbook([
        {'id':'42','isLand':land,'areaUnit':area_unit,
         'area':area,'pricePerUnit':unit_price,'price':1000000,
         'hasNds':False,'separateEntrance':False,'hasBathroom':True}
    ], 'land' if land else 'commercial', {'cost','area'})
    sheet = load_workbook(io.BytesIO(content)).active
    values = dict(zip([c.value for c in sheet[1]], [c.value for c in sheet[2]]))
    assert values['Площадь, м²'] == 1000
    assert values['Цена за м² (₽)'] == 1000
    assert values['Цена (₽)'] == 1000000
    assert values['НДС'] == 'Не включён / не облагается'
    assert values['Отдельный вход'] == 'Нет'
    assert values['Санузел'] == 'Да'


def test_repeated_device_key_does_not_consume_extra_slot(client, cleanup_users):
    user = register_user(client, 'v2_device')
    cleanup_users.append(user.email)
    headers = bearer(user.access_token)
    first = client.post('/api/devices', headers=headers,
                        json={'deviceName':'Browser A','deviceKey':'a'*48})
    assert first.status_code == 201
    second = client.post('/api/devices', headers=headers,
                         json={'deviceName':'Browser B','deviceKey':'b'*48})
    assert second.status_code == 201
    repeat = client.post('/api/devices', headers=headers,
                         json={'deviceName':'Browser A','deviceKey':'a'*48})
    assert repeat.status_code == 201
    assert repeat.json()['device']['id'] == first.json()['device']['id']
    assert len(client.get('/api/devices', headers=headers).json()['devices']) == 2
    assert client.post('/api/devices', headers=headers,
                       json={'deviceName':'Browser C','deviceKey':'c'*48}).status_code == 409


def test_orders_only_owner_can_delete_and_paid_orders_are_preserved(client, cleanup_users, admin_headers):
    owner = register_user(client, 'v2_order')
    other = register_user(client, 'v2_other')
    cleanup_users.extend([owner.email, other.email])
    headers = bearer(owner.access_token)
    def order():
        response = client.post('/api/billing/orders', headers=headers,json={'planCode':'solo'})
        assert response.status_code == 201
        return response.json()['orderUid']
    unpaid = order()
    assert client.delete('/api/billing/orders/'+unpaid, headers=bearer(other.access_token)).status_code == 404
    assert client.delete('/api/billing/orders/'+unpaid, headers=headers).status_code == 200
    paid = order()
    assert client.post('/api/billing/orders/'+paid+'/mark-paid',headers=headers).status_code == 200
    assert client.post('/api/billing/orders/'+paid+'/confirm',headers=admin_headers).status_code == 200
    assert client.delete('/api/billing/orders/'+paid,headers=headers).status_code == 404
