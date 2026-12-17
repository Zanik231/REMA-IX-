# LandScope API — шпаргалка для фронтенда

Актуально для backend-версии `0.5.0`. Все пути ниже указаны относительно базового URL.

## 1. Базовый URL и заголовки

- Локально: `http://localhost/api`
- Продакшен: `https://<домен>/api`
- Swagger: `/docs`, OpenAPI: `/openapi.json`

Заголовки:

```http
Authorization: Bearer <accessToken>
X-Device-Key: <deviceKey>
Content-Type: application/json
```

- `Authorization` нужен для `/auth/me`, устройств, организации, оплаты, выгрузок и истории.
- `X-Device-Key` опционален: позволяет привязать запрос к конкретному устройству.
- Если на сервере `AUTH_REQUIRED_FOR_DATA=false` (dev), каталог, отчёты, аналоги и поиск доступны без токена. В продакшене по умолчанию `true`.
- Ответы API не кэшируются (`Cache-Control: no-store`), кроме внутреннего 30-секундного кэша каталога на сервере.

## 2. Аутентификация и одноразовые ссылки

### POST `/auth/register`

Создаёт пользователя и персональную организацию. Сразу выдаёт одноразовую ссылку подтверждения email.

```json
{
  "email": "user@example.com",
  "password": "Password123!",
  "fullName": "Иван Петров"
}
```

- `email` обязателен, до 255 символов, нормализуется (`strip().lower()`).
- `password` — 6..72 символа и не более 72 байт UTF-8.
- `fullName` необязателен, по умолчанию `"user"`, 1..255 символов.

Ответ `201`:

```json
{
  "user": {
    "id": 1,
    "email": "user@example.com",
    "fullName": "Иван Петров",
    "role": "user",
    "emailVerified": false,
    "demoExportsLeft": 5,
    "paidExportsLeft": 0,
    "createdAt": "2026-11-25T10:00:00+00:00"
  },
  "link": {
    "purpose": "verify_email",
    "email": "user@example.com",
    "expiresAt": "2026-11-25T10:15:00+00:00",
    "cooldownSeconds": 60,
    "emailSent": true,
    "devLink": "http://localhost/auth/link?token=...&purpose=verify_email",
    "devToken": "..."
  },
  "message": "Регистрация создана. Активируйте аккаунт по одноразовой ссылке (действует 15 минут)."
}
```

`devLink` и `devToken` возвращаются только при `AUTH_DEV_RETURN_LINKS=true`. В продакшене их нет — ссылка приходит письмом.

### POST `/auth/links/request`

Повторно отправляет ссылку.

```json
{ "email": "user@example.com", "purpose": "magic_login" }
```

`purpose`: `verify_email`, `magic_login`, `password_reset`.

Ответ:

```json
{
  "link": {
    "purpose": "magic_login",
    "email": "user@example.com",
    "expiresAt": "2026-11-25T10:15:00+00:00",
    "cooldownSeconds": 60,
    "emailSent": true,
    "devToken": "..."
  },
  "message": "Одноразовая ссылка сформирована (действует 15 минут)."
}
```

Ограничения: ссылка живёт 15 минут, повторная отправка — не чаще одного раза в 60 секунд (`429`).

### GET `/auth/links/verify?token=...`

Проверяет ссылку без её использования.

```json
{
  "valid": true,
  "purpose": "magic_login",
  "email": "user@example.com",
  "expiresAt": "2026-11-25T10:15:00+00:00"
}
```

### POST `/auth/links/consume`

Погашает ссылку. Для `verify_email` и `magic_login` подтверждает email и возвращает токен. Для `password_reset` обязателен `newPassword`.

```json
{ "token": "...", "newPassword": "NewPassword123!" }
```

Ответ:

```json
{
  "accessToken": "<jwt>",
  "tokenType": "bearer",
  "purpose": "magic_login",
  "user": { "...": "профиль пользователя" }
}
```

### POST `/auth/login`

```json
{
  "email": "user@example.com",
  "password": "Password123!",
  "deviceId": 12
}
```

`deviceId` опционален; если передан, устройство должно быть активным. Ответ — `accessToken`, `tokenType`, `user`. JWT живёт `JWT_TTL_HOURS` (по умолчанию 168 часов).

### POST `/auth/change-password`

Смена пароля текущего пользователя (в т.ч. администратора). Требует `Authorization`.

    { "currentPassword": "OldPassword123!", "newPassword": "NewPassword123!" }

### POST `/auth/logout`

```json
{ "ok": true, "message": "Сессия завершена на клиенте." }
```

Сервер не хранит JWT-сессию: фронтенд просто удаляет токен.

### GET `/auth/me`

Требует `Authorization`.

```json
{
  "user": { "...": "профиль" },
  "devices": [
    {
      "id": 12,
      "deviceName": "Ноутбук",
      "userAgent": "Mozilla/5.0 ...",
      "lastIp": "10.0.0.2",
      "isActive": true,
      "lastSeenAt": "2026-11-25T10:00:00+00:00",
      "createdAt": "2026-11-20T09:00:00+00:00"
    }
  ],
  "activeDevicesCount": 1,
  "maxDevices": 2,
  "activeSubscription": null
}
```

## 3. Устройства

Максимум **2 активных устройства** на пользователя.

### GET `/devices`

```json
{
  "devices": [ { "id": 12, "deviceName": "PC", "isActive": true, "...": "..." } ],
  "activeCount": 1,
  "maxDevices": 2
}
```

### POST `/devices`

```json
{ "deviceName": "Рабочий ноутбук", "deviceKey": "optional-custom-key" }
```

`deviceKey` необязателен, минимум 8 символов. Если не передан, сервер сгенерирует ключ.

Ответ `201`:

```json
{
  "device": { "id": 13, "deviceName": "Рабочий ноутбук", "isActive": true, "...": "..." },
  "deviceKey": "<ключ>",
  "deviceToken": "<jwt, привязанный к устройству>",
  "activeCount": 2,
  "maxDevices": 2
}
```

Сохраните `deviceKey`: он передаётся в `X-Device-Key`. При превышении лимита — `409`.

### DELETE `/devices/{device_id}`

```json
{
  "ok": true,
  "revokedDeviceId": 13,
  "activeCount": 1,
  "maxDevices": 2
}
```

## 4. Организация и команда

### GET `/org`

```json
{
  "organization": { "id": 1, "name": "Личная организация", "myRole": "owner", "createdAt": "..." },
  "activeSubscription": {
    "id": 3,
    "planCode": "team_3",
    "planName": "До 3 пользователей (1 месяц)",
    "maxUsers": 3,
    "startsAt": "...",
    "endsAt": "..."
  },
  "members": [
    { "userId": 1, "email": "owner@example.com", "fullName": "Владелец", "role": "owner", "joinedAt": "..." }
  ],
  "membersCount": 1,
  "maxUsers": 3
}
```

Без подписки `activeSubscription = null`, `maxUsers = 1`.

### POST `/org/invite`

Только владелец и только при активной подписке `team_3` / `unlimited`.

```json
{ "email": "member@example.com" }
```

Ответ содержит `purpose: "org_invite"`, `organizationId`, `expiresAt`, `emailSent`, при dev-режиме — `devToken`. Кулдаун 60 секунд.

### POST `/org/invite/accept`

Приглашённый пользователь принимает приглашение.

```json
{ "token": "..." }
```

```json
{ "ok": true, "organizationId": 1, "membersCount": 2 }
```

### DELETE `/org/members/{user_id}`

Только владелец. Удаляет участника; владельца удалить нельзя.

```json
{ "ok": true, "removedUserId": 5 }
```

## 5. Тарифы, СБП и ЮKassa

Дополнительно доступны планы на **6 месяцев (`*_6m`, -12%)** и **12 месяцев (`*_12m`, -25%)**: `solo_6m`, `solo_12m`, `team_3_6m`, `team_3_12m`, `unlimited_6m`, `unlimited_12m`. При продлении того же `tier` оставшиеся дни добавляются к `endsAt`.

### GET `/plans` (доп. поля: `tier`, `billingMonths`, `discountPercent`, `pricePerMonthRub`, `maxDevicesTotal`)

```json
{
  "plans": [
    {
      "code": "demo",
      "name": "Демо-доступ (5 выгрузок)",
      "priceRub": 0,
      "durationDays": null,
      "maxUsers": 1,
      "maxDevicesPerUser": 2,
      "exportsQuota": 5
    },
    {
      "code": "single_export",
      "name": "Разовая выгрузка",
      "priceRub": 490,
      "durationDays": null,
      "maxUsers": 1,
      "maxDevicesPerUser": 2,
      "exportsQuota": 1
    },
    {
      "code": "solo",
      "name": "1 пользователь (1 месяц)",
      "priceRub": 4990,
      "durationDays": 30,
      "maxUsers": 1,
      "maxDevicesPerUser": 2,
      "exportsQuota": null
    },
    {
      "code": "team_3",
      "name": "До 3 пользователей (1 месяц)",
      "priceRub": 6990,
      "durationDays": 30,
      "maxUsers": 3,
      "maxDevicesPerUser": 2,
      "exportsQuota": null
    },
    {
      "code": "unlimited",
      "name": "Безлимит пользователей (1 месяц)",
      "priceRub": 11990,
      "durationDays": 30,
      "maxUsers": null,
      "maxDevicesPerUser": 2,
      "exportsQuota": null
    }
  ]
}
```

`maxUsers: null` — без ограничения. `exportsQuota: null` — без ограничения по количеству выгрузок.

### POST `/billing/orders`

```json
{ "planCode": "team_3" }
```

Ответ `201`:

```json
{
  "orderUid": "ord_ab12cd34ef56gh78",
  "planCode": "team_3",
  "planName": "До 3 пользователей (1 месяц)",
  "amountRub": 6990,
  "paymentMethod": "sbp_qr",
  "paymentCode": "LS-A1B2C3",
  "qrPayload": "ST00012|Name=...|Sum=699000|Purpose=...",
  "confirmationUrl": null,
  "status": "pending",
  "createdAt": "2026-11-25T10:00:00+00:00"
}
```

`qrPayload` — строка для QR СБП; `confirmationUrl` заполняется при включённой ЮKassa (вебхук: `POST /billing/webhook/yookassa`).

### GET `/billing/orders`

```json
{
  "orders": [
    {
      "orderUid": "ord_...",
      "planCode": "team_3",
      "planName": "...",
      "amountRub": 6990,
      "paymentCode": "LS-A1B2C3",
      "qrPayload": "...",
      "status": "pending",
      "userMarkedPaidAt": null,
      "confirmedAt": null,
      "createdAt": "..."
    }
  ]
}
```

### POST `/billing/orders/{order_uid}/mark-paid`

Пользователь отмечает, что оплатил.

```json
{
  "orderUid": "ord_...",
  "status": "awaiting_confirm",
  "userMarkedPaidAt": "2026-11-25T10:05:00+00:00",
  "message": "Отметка принята. Ожидает подтверждения оплаты."
}
```

### GET `/billing/orders/pending`

Открытые заказы (`awaiting_confirm`, `pending`), требует `X-Admin-Token`.

### POST `/billing/orders/{order_uid}/confirm`

Подтверждение оплаты администратором. Заголовок:

```http
X-Admin-Token: <LANDSCOPE_ADMIN_TOKEN>
```

При успехе активируется подписка/выгрузка. Без/с неверным токеном — `403`.

## 6. Серверные выгрузки

Выгрузки `/exports/catalog/xlsx` и `/exports/report/csv` **строго требуют активное устройство** (`Authorization: Bearer <deviceToken>` или `Authorization: Bearer <accessToken>` + `X-Device-Key`; без него — `401`). Если лимит исчерпан — `402`.

### POST `/exports/catalog/xlsx`

Тело — те же фильтры, что у каталога (`ListingQuery`):

```json
{ "section": "land", "operation": "sale", "region": "Томская область" }
```

Ответ — бинарный `.xlsx` (`application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`). Заголовки квот:

```http
X-Export-Charge-Source: demo | paid | subscription
X-Demo-Exports-Left: 4
X-Paid-Exports-Left: 0
```

### POST `/exports/report/csv`

```json
{
  "start": "2026-08-01",
  "end": "2026-11-30",
  "interval": "month",
  "section": "land",
  "operation": "sale",
  "region": "Томская область"
}
```

Ответ — `.csv` с BOM, разделитель `;`. Заголовки квот те же.

### GET `/exports/history`

```json
{
  "demoExportsLeft": 4,
  "paidExportsLeft": 0,
  "history": [
    {
      "id": 10,
      "exportType": "catalog_xlsx",
      "rowsCount": 120,
      "chargeSource": "demo",
      "createdAt": "2026-11-25T10:00:00+00:00"
    }
  ]
}
```

## 7. Каталог, участки и поиск по радиусу

### GET `/catalog/commercial`

Возвращает **массив** `Listing`.

Без query-параметров отдаёт весь коммерческий каталог из 30-секундного кэша — это старый режим, полностью совместимый с текущим фронтендом.

С параметрами выполняет серверный поиск:

| Параметр | Тип | Описание |
|---|---|---|
| `section` | string | `commercial` (по умолчанию), `residential`, `structures` |
| `lat`, `lon` | float | Точка поиска; только парой |
| `radiusKm` | float | Радиус в км, `0 < radiusKm <= 500` |
| `radiusMeters` | float | Радиус в метрах, `50..500000`; нельзя вместе с `radiusKm` |
| `addressQuery` | string | Адрес/улица, 3..255 символов |
| `operation` | string | `sale` или `rent` |
| `region`, `district` | string | Фильтры по региону/району |
| `minArea`, `maxArea` | float | Площадь |
| `minPrice`, `maxPrice` | float | Цена |
| `minPricePerUnit`, `maxPricePerUnit` | float | Цена за единицу |
| `search` | string | Поиск по названию, адресу, кадастровому номеру |
| `sort` | string | `price-asc`, `price-desc`, `area-asc`, `area-desc` |
| `limit`, `offset` | int | Пагинация |

Примеры:

```http
GET /api/catalog/commercial
GET /api/catalog/commercial?lat=56.4977&lon=84.9744&radiusKm=20
GET /api/catalog/commercial?addressQuery=Томск, Котовского 6&radiusMeters=600
GET /api/catalog/commercial?addressQuery=Томск, Котовского 6&radiusKm=30
GET /api/catalog/commercial?operation=sale&minArea=500&sort=price-asc
```

Для адреса без координат сервер сам геокодирует его через Nominatim и фильтрует по PostGIS. Если адрес не найден — `404`.

### POST `/catalog/commercial/search`

То же самое, но с пагинацией и `center` в ответе.

```json
{
  "section": "commercial",
  "addressQuery": "Томск, Котовского 6",
  "radiusMeters": 600,
  "operation": "sale",
  "page": 1,
  "pageSize": 12
}
```

Ответ:

```json
{
  "total": 13,
  "pages": 2,
  "items": [ { "id": "123", "distanceMeters": 420.5, "distanceKm": 0.42, "...": "..." } ],
  "center": {
    "lat": 56.4977,
    "lon": 84.9744,
    "displayName": "Томск, улица Котовского, 6, Россия",
    "radiusKm": 0.6
  }
}
```

`center` присутствует только при активном радиусе. `distanceMeters` / `distanceKm` появляются у объектов, для которых есть координаты.

### POST `/listings`

Вкладка участков. Принимает тот же `ListingQuery`, включая `addressQuery`, `radiusMeters`, `radiusKm`, `lat`, `lon`. Ответ — `ListingPage` с `center`, как выше.

```json
{
  "section": "land",
  "addressQuery": "Томск, Котовского 6",
  "radiusMeters": 600,
  "page": 1,
  "pageSize": 12
}
```

### GET `/geo/suggest`

Подсказки адресов для автокомплита.

```http
GET /api/geo/suggest?q=Томск, Котовского 6&limit=5
```

- `q` — 3..255 символов;
- `limit` — 1..10, по умолчанию 5.

Ответ:

```json
[
  {
    "displayName": "Томск, улица Котовского, 6, Россия",
    "lat": 56.4977,
    "lon": 84.9744
  }
]
```

Источник — OpenStreetMap Nominatim (`countrycodes=ru`), кэш 24 часа. При недоступности Nominatim используется локальная БД адресов. Пустой массив означает, что ничего не найдено.

### Фильтры для формы

### GET `/meta/filters?section=land`

```json
{
  "districts": ["..."],
  "regions": ["..."],
  "categories": ["..."],
  "vri": ["..."],
  "conditions": ["..."],
  "locations": [ { "region": "Томская область", "district": "Томский район" } ]
}
```

### GET `/report/total-count?section=land`

```json
{ "total": 1831 }
```

### POST `/report/calculate`

```json
{
  "start": "2026-08-01",
  "end": "2026-11-30",
  "interval": "month",
  "section": "land",
  "operation": "sale",
  "region": "Томская область"
}
```

Ответ:

```json
{
  "summary": {
    "totalAnnouncements": 120,
    "averagePrice": 1250000.0,
    "medianPrice": 1100000.0,
    "priceChangeDeltaPercentage": 4.2,
    "countChangeDeltaPercentage": -1.5
  },
  "timeline": [
    {
      "period": "2026-08",
      "announcementCount": 40,
      "average": 1200000.0,
      "median": 1050000.0,
      "minimumPerUnit": 500.0,
      "maximumPerUnit": 3000.0
    }
  ],
  "historyTimeline": [],
  "areaAnalytics": [
    {
      "segmentGroup": "до 10 соток",
      "announcementCount": 30,
      "average": 900000.0,
      "median": 850000.0,
      "minimumPerUnit": 500.0,
      "maximumPerUnit": 2000.0
    }
  ]
}
```

Если данных нет — `{ "message": "..." }`.

### POST `/analog/find`

Принимает `ListingQuery`, возвращает массив похожих `Listing`.

### Исправления объявлений

- `POST /corrections` — публичный, `Content-Type: application/json`:
  ```json
  { "listingId": "123", "message": "Неверная площадь, должно быть 600 м²" }
  ```
  Ответ `201`: `{ "id": "..." }`.
- `GET /corrections` — только с `Authorization: Bearer <LANDSCOPE_ADMIN_TOKEN>`, возвращает массив заявок.
- `PATCH /corrections` — админский:
  ```json
  { "id": "...", "status": "accepted" }
  ```
  Допустимые статусы: `accepted`, `rejected`.
- `PUT/DELETE/OPTIONS /corrections` — `405`.

### Медиа

- `GET /listing-photos?id=123` — до 5 URL фото.
- `GET /listing-screenshot?id=123` — PNG-скриншот.
- `HEAD /listing-screenshot?id=123` — только заголовки.
- `GET /media/<path>` — файл из медиа-каталога.

### Служебное

- `GET /health` — `{ "status": "ok", "database": "ok", "marketSupplyCount": 1831, "mediaDir": "..." }`.
- `GET /` — описание сервиса.

## 8. HTTP-ошибки

| Код | Когда возникает | Что делать на фронте |
|---|---|---|
| `400` | Некорректный период отчёта, пустой/битый JSON исправления, неверный статус | Показать `message`/`detail`, исправить ввод |
| `401` | Нет/просрочен/невалиден `Authorization`, устройство отключено, неверный пароль | Разлогинить, открыть форму входа, обновить токен |
| `402` | Закончились демо/оплаченные выгрузки | Показать оплату: `single_export` или подписку |
| `403` | Аккаунт заблокирован, email не подтверждён, нет прав владельца, неверный `X-Admin-Token`, чужой Origin | Показать причину; для email — отправить ссылку повторно |
| `404` | Адрес не найден, ссылка/заказ/участник/устройство отсутствуют | Для адреса — уточнить улицу/дом или выбрать точку на карте |
| `409` | Email уже занят, лимит устройств (2), лимит участников организации | Показать лимит, предложить удалить устройство/повысить тариф |
| `410` | Одноразовая ссылка уже использована или истекла (15 минут) | Запросить новую ссылку |
| `413` | Тело запроса исправления больше 16 КБ | Сократить сообщение |
| `415` | `POST /corrections` без `Content-Type: application/json` | Выставить заголовок |
| `422` | Ошибка валидации полей (email, пароль, `fullName`, `deviceId`, `lat/lon`, радиус, пагинация) | Разобрать `detail[]` и подсветить поля |
| `429` | Кулдаун ссылки/приглашения (60 секунд) | Взять `retryAfterSeconds` и заблокировать кнопку |
| `503` | Недоступна PostgreSQL или внешний сервис | Показать «попробуйте позже», повторить запрос |

Формат ошибок:

```json
{ "detail": "Текст ошибки" }
```

или для части роутов:

```json
{ "message": "Текст ошибки" }
```

`422` от FastAPI:

```json
{
  "detail": [
    {
      "type": "value_error",
      "loc": ["body", "fullName"],
      "msg": "Value error, Имя не может состоять только из пробелов.",
      "input": "   "
    }
  ]
}
```

`429` всегда содержит `retryAfterSeconds`:

```json
{
  "detail": "Повторная отправка будет доступна через 42 сек.",
  "retryAfterSeconds": 42
}
```

## 9. Готовые fetch-обёртки

```js
const API_BASE = "http://localhost/api";

function getToken() {
  return localStorage.getItem("landscope_token") || "";
}

async function apiFetch(path, { method = "GET", body, headers = {}, ...rest } = {}) {
  const response = await fetch(`${API_BASE}${path}`, {
    method,
    ...rest,
    headers: {
      ...(body ? { "Content-Type": "application/json" } : {}),
      ...(getToken() ? { Authorization: `Bearer ${getToken()}` } : {}),
      ...headers,
    },
    body: body ? JSON.stringify(body) : undefined,
  });

  if (response.status === 204) return null;

  const isJson = (response.headers.get("content-type") || "").includes("application/json");
  const payload = isJson ? await response.json() : await response.blob();

  if (!response.ok) {
    const error = new Error(
      payload?.detail || payload?.message || `HTTP ${response.status}`
    );
    error.status = response.status;
    error.payload = payload;
    error.retryAfterSeconds = payload?.retryAfterSeconds;
    throw error;
  }
  return payload;
}

// Пример: подсказки адреса
const suggestions = await apiFetch(
  `/geo/suggest?q=${encodeURIComponent("Томск, Котовского 6")}&limit=5`
);

// Пример: поиск в радиусе 600 м от улицы
const page = await apiFetch("/catalog/commercial/search", {
  method: "POST",
  body: {
    addressQuery: "Томск, Котовского 6",
    radiusMeters: 600,
    page: 1,
    pageSize: 12,
  },
});

// Пример: скачивание XLSX с квотами
const response = await fetch(`${API_BASE}/exports/catalog/xlsx`, {
  method: "POST",
  headers: {
    "Content-Type": "application/json",
    Authorization: `Bearer ${getToken()}`,
    "X-Device-Key": localStorage.getItem("landscope_device_key") || "",
  },
  body: JSON.stringify({ section: "land" }),
});
if (response.status === 402) {
  // предложить оплату
}
const blob = await response.blob();
const demoLeft = response.headers.get("X-Demo-Exports-Left");
```

При `429`:

```js
try {
  await apiFetch("/auth/links/request", {
    method: "POST",
    body: { email, purpose: "magic_login" },
  });
} catch (error) {
  if (error.status === 429) {
    startCooldown(error.retryAfterSeconds ?? 60);
  }
}
```

## 10. Внутренняя админка (фронту верстать не нужно)

- Веб-панель встроена в бэкенд по скрытому маршруту `ADMIN_UI_PATH` (по умолчанию `/ops-7f3a9c`; старый `/admin` отдаёт `404`).
- Вход только по `email` + `password` пользователя с `role = 'admin'`; вкладки (Оплаты СБП / Пользователи / Исправления) и смена пароля показываются только после авторизации.
- API-маршруты `/api/admin/orders`, `/api/admin/users`, `/api/admin/users/{user_id}/toggle-active` скрыты из `/docs` (`include_in_schema=False`) и принимают JWT с `role = 'admin'` либо `X-Admin-Token`.

## 11. Что находится в Личном кабинете (ЛК) пользователя

1. **Профиль и безопасность (`GET /api/auth/me`):** `email`, `fullName`, статус `emailVerified` (повторная отправка письма подтверждения — `POST /api/auth/links/request` с `purpose: "verify_email"`), смена пароля (`POST /api/auth/change-password`).
2. **Квоты и история выгрузок (`GET /api/exports/history`):** остаток `demoExportsLeft` и `paidExportsLeft`, активная подписка, лог выгрузок (`catalog_xlsx`, `report_csv`).
3. **Устройства (`GET /api/devices`, `POST /api/devices`, `DELETE /api/devices/{id}`):** лимит **2 активных устройства**; при добавлении сохранять `deviceKey`/`deviceToken` и передавать `X-Device-Key` (обязательно для `/api/exports/*`).
4. **Тарифы и оплата (`GET /api/plans`, `POST /api/billing/orders`, `GET /api/billing/orders`, `POST /api/billing/orders/{orderUid}/mark-paid`):** планы 1 / 6 (-12%) / 12 (-25%) мес., редирект на `confirmationUrl` (ЮKassa) или QR СБП по `qrPayload` + кнопка «Я оплатил».
5. **Команда и организация (`GET /api/org`, `POST /api/org/invite`, `POST /api/org/invite/accept`, `DELETE /api/org/members/{userId}`):** участники, приглашения на email для тарифов `team_3*` и `unlimited*`.
