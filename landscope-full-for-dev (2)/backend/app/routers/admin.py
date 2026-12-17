from typing import Any

from fastapi import APIRouter, Header, Path, Query
from fastapi.responses import HTMLResponse

from ..config import settings
from ..schemas.common import MAX_ID
from ..services import billing as billing_service

router = APIRouter(prefix="/admin", tags=["admin"], include_in_schema=False)
ui_router = APIRouter(tags=["admin"])


@router.get("/orders")
def admin_orders(
    status: str | None = Query(default=None),
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    return billing_service.list_admin_orders(x_admin_token, status_filter=status, authorization=authorization)


@router.get("/users")
def admin_users(
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    return billing_service.list_admin_users(x_admin_token, authorization=authorization)


@router.post("/users/{user_id}/toggle-active")
def admin_toggle_user(
    user_id: int = Path(ge=1, le=MAX_ID),
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    return billing_service.toggle_admin_user_active(x_admin_token, user_id, authorization=authorization)


_ADMIN_HTML = """<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <meta name="robots" content="noindex,nofollow">
  <title>LandScope — Вход</title>
  <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/@picocss/pico@2/css/pico.min.css">
  <style>
    body{padding:1.2rem}.row{display:flex;gap:.75rem;flex-wrap:wrap;align-items:center}
    .badge{padding:.15rem .5rem;border-radius:6px;font-size:.82rem;background:#e2e8f0;color:#0f172a}
    .ok{background:#dcfce7;color:#166534}.warn{background:#fef3c7;color:#92400e}
    table td,table th{font-size:.88rem}
  </style>
</head>
<body>
<main class="container">
  <h2 id="titleH">Вход</h2>
  <article>
    <form id="loginForm" class="row">
      <input id="email" type="email" placeholder="Email" required style="flex:1;min-width:200px;margin:0">
      <input id="pass" type="password" placeholder="Пароль" required style="flex:1;min-width:180px;margin:0">
      <button type="submit" style="width:auto;margin:0">Войти</button>
    </form>
    <div id="sessionBar" class="row" style="display:none;justify-content:space-between">
      <span id="who"></span>
      <div class="row">
        <button id="pwdBtn" class="secondary" style="width:auto;margin:0">Сменить пароль</button>
        <button id="reloadBtn" class="secondary" style="width:auto;margin:0">Обновить</button>
        <button id="logoutBtn" class="outline secondary" style="width:auto;margin:0">Выйти</button>
      </div>
    </div>
    <form id="pwdForm" class="row" style="display:none;margin-top:.75rem">
      <input id="curPass" type="password" placeholder="Текущий пароль" required style="flex:1;min-width:170px;margin:0">
      <input id="newPass" type="password" placeholder="Новый пароль (от 6 симв.)" required style="flex:1;min-width:190px;margin:0">
      <button type="submit" style="width:auto;margin:0">Сохранить</button>
    </form>
    <small id="msg"></small>
  </article>
  <div id="tabsBar" class="row" style="display:none;margin-bottom:1rem">
    <button data-tab="orders" class="tabBtn" style="width:auto">Оплаты СБП</button>
    <button data-tab="users" class="tabBtn secondary" style="width:auto">Пользователи</button>
    <button data-tab="corr" class="tabBtn secondary" style="width:auto">Исправления</button>
  </div>
  <section id="panel"></section>
</main>
<script>
const K_B="ls_adm_bearer",K_L="ls_adm_lbl";
let tab="orders";
const el=id=>document.getElementById(id);
const ce=(t,txt,cls)=>{const n=document.createElement(t);if(txt!=null)n.textContent=String(txt);if(cls)n.className=cls;return n;};
const hasAuth=()=>Boolean(sessionStorage.getItem(K_B));
const clearAuth=()=>{sessionStorage.removeItem(K_B);sessionStorage.removeItem(K_L);};
async function api(url,opt={}){
  const h=Object.assign({},opt.headers||{});
  const b=sessionStorage.getItem(K_B);
  if(b)h["Authorization"]="Bearer "+b;
  const r=await fetch(url,Object.assign({},opt,{headers:h}));
  const d=await r.json().catch(()=>({}));
  if(!r.ok){
    if(r.status===401||r.status===403)clearAuth();
    throw new Error(d.detail||d.message||("HTTP "+r.status));
  }
  return d;
}
function mkTable(heads,rows){
  const f=document.createElement("figure"),tb=document.createElement("table"),th=document.createElement("thead"),tr=document.createElement("tr");
  heads.forEach(h=>tr.appendChild(ce("th",h)));th.appendChild(tr);tb.appendChild(th);
  const body=document.createElement("tbody");
  rows.forEach(r=>{const x=document.createElement("tr");r.forEach(c=>x.appendChild(c instanceof Node?c:ce("td",c)));body.appendChild(x);});
  tb.appendChild(body);f.appendChild(tb);return f;
}
function syncUI(){
  const ok=hasAuth();
  el("loginForm").style.display=ok?"none":"flex";
  el("sessionBar").style.display=ok?"flex":"none";
  el("tabsBar").style.display=ok?"flex":"none";
  if(!ok){el("pwdForm").style.display="none";el("curPass").value="";el("newPass").value="";}
  el("titleH").textContent=ok?"Панель управления":"Вход";
  el("who").textContent=ok?("Аккаунт: "+(sessionStorage.getItem(K_L)||"")):"";
}
async function load(){
  syncUI();
  const p=el("panel");p.replaceChildren();el("msg").textContent="";
  if(!hasAuth())return;
  try{
    if(tab==="orders"){
      const d=await api("/api/admin/orders");
      const rows=d.orders.map(o=>{
        const st=ce("td");st.appendChild(ce("span",o.status,"badge "+(o.status==="paid"?"ok":o.status==="awaiting_confirm"?"warn":"")));
        const act=ce("td");
        if(o.status!=="paid"){
          const b=ce("button","Подтвердить");b.style.padding=".25rem .6rem";
          b.onclick=async()=>{await api("/api/billing/orders/"+o.orderUid+"/confirm",{method:"POST"});load();};
          act.appendChild(b);
        }else act.textContent=o.confirmedBy||"paid";
        return [o.paymentCode,o.buyerEmail,o.planCode,o.amountRub+" ₽",st,(o.createdAt||"").slice(0,16),act];
      });
      p.appendChild(mkTable(["Код","Email","Тариф","Сумма","Статус","Создан","Действие"],rows));
    }else if(tab==="users"){
      const d=await api("/api/admin/users");
      const rows=d.users.map(u=>{
        const act=ce("td");
        const b=ce("button",u.isActive?"Блокировать":"Разблокировать",u.isActive?"secondary":"");b.style.padding=".25rem .6rem";
        b.onclick=async()=>{await api("/api/admin/users/"+u.id+"/toggle-active",{method:"POST"});load();};
        act.appendChild(b);
        return [u.id,u.email,u.emailVerified?"Да":"Нет",u.activePlanCode||"—",u.demoExportsLeft+" / "+u.paidExportsLeft,u.activeDevicesCount+"/"+u.maxDevices,u.isActive?"Активен":"Бан",act];
      });
      p.appendChild(mkTable(["ID","Email","Вериф.","Тариф","Демо/Разов.","Устр.","Статус","Действие"],rows));
    }else{
      const d=await api("/api/corrections");
      const rows=d.map(c=>{
        const act=ce("td");
        if(c.status==="pending"){
          const b1=ce("button","Принять");b1.style.padding=".2rem .5rem";b1.style.marginRight=".3rem";
          b1.onclick=async()=>{await api("/api/corrections",{method:"PATCH",headers:{"Content-Type":"application/json"},body:JSON.stringify({id:c.id,status:"accepted"})});load();};
          const b2=ce("button","Отклонить","secondary");b2.style.padding=".2rem .5rem";
          b2.onclick=async()=>{await api("/api/corrections",{method:"PATCH",headers:{"Content-Type":"application/json"},body:JSON.stringify({id:c.id,status:"rejected"})});load();};
          act.append(b1,b2);
        }else act.textContent=c.status;
        return [c.listingId,c.message,c.status,(c.createdAt||"").slice(0,16),act];
      });
      p.appendChild(mkTable(["Объект","Сообщение","Статус","Дата","Действие"],rows));
    }
  }catch(e){syncUI();el("panel").replaceChildren();el("msg").textContent=e.message;}
}
el("loginForm").onsubmit=async e=>{
  e.preventDefault();el("msg").textContent="";
  try{
    const d=await api("/api/auth/login",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({email:el("email").value.trim(),password:el("pass").value})});
    if(!d.user||d.user.role!=="admin")throw new Error("Недостаточно прав.");
    sessionStorage.setItem(K_B,d.accessToken);sessionStorage.setItem(K_L,d.user.email);
    load();
  }catch(err){clearAuth();syncUI();el("msg").textContent=err.message;}
};
el("pwdBtn").onclick=()=>{const f=el("pwdForm");f.style.display=f.style.display==="none"?"flex":"none";};
el("pwdForm").onsubmit=async e=>{
  e.preventDefault();el("msg").textContent="";
  try{
    const d=await api("/api/auth/change-password",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({currentPassword:el("curPass").value,newPassword:el("newPass").value})});
    el("curPass").value="";el("newPass").value="";el("pwdForm").style.display="none";
    el("msg").textContent=d.message||"Пароль изменён.";
  }catch(err){el("msg").textContent=err.message;}
};
el("logoutBtn").onclick=()=>{clearAuth();load();};
el("reloadBtn").onclick=load;
document.querySelectorAll(".tabBtn").forEach(b=>b.onclick=()=>{
  tab=b.dataset.tab;
  document.querySelectorAll(".tabBtn").forEach(x=>x.classList.toggle("secondary",x.dataset.tab!==tab));
  load();
});
load();
</script>
</body></html>"""


@ui_router.get(settings.admin_ui_path, response_class=HTMLResponse, include_in_schema=False)
def admin_ui() -> HTMLResponse:
    return HTMLResponse(content=_ADMIN_HTML)
