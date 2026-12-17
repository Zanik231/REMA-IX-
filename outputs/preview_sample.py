import os,sys,json
os.environ['PGOPTIONS']='-c default_transaction_read_only=on'
sys.path.insert(0,'/app')
from app.repositories.listings import fetch_listing_rows
from app.services.listings import normalize_row
from app.schemas.listing import Listing
rows=fetch_listing_rows()
row=next(x for x in rows if str(x['externalId'])==sys.argv[1]) if len(sys.argv)>1 else next(x for x in rows if str(x['id'])=='1088')
print(json.dumps(Listing.model_validate(normalize_row(row)).model_dump(mode='json'),ensure_ascii=False))
