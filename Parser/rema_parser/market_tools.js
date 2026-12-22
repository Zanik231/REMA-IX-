// Личные решения привязаны к версии данных. Исходная карточка в базе сохраняется.
Object.assign(labels,{valuation_conflict:'Оценки расходятся',deal:'Ниже медианы',similar:'Похожие фото',fav:'★ Избранное',done:'Проверенные'});
Object.assign(labels,{stale:'Актуальность не подтверждена',suspect:'Сомнительные цены',combined:'Единый объект',long:'Долгая экспозиция',approved:'Подтверждено в БД'});
Object.assign(keys,{lat:'Широта',lon:'Долгота'});
Object.assign(labels,{missing_period:'Без периода',period_hint:'Есть подсказка'});
Object.assign(labels,{priced_high:'Выше диапазона',valued:'Есть оценка',disputed:'Противоречия'});
Object.assign(labels,{suggestions:'Подсказки',transient:'Временно недоступны',reactivated:'Сняты и вернулись',
 real_drop:'Снижение от первой цены',rebound:'После повышения',photo_check:'Проверить фото',notes:'Мои заметки'});
Object.assign(keys,{review_kind:'Подтверждённый тип',type:'Тип',purpose:'Назначение'});
const eligible=r=>r.active&&!r.stale&&!r.price_issue&&!r.tags.includes('transient');
if(data.collection)$('decisions').before(link('Ход сбора','collection-status.html'));
if(data.health)$('decisions').before(link('Состояние парсера','health.html'));
const priceLabels={absent:'Цена не указана',parse_error:'Не удалось разобрать цену',negotiable:'Договорная цена',
 auction_start:'Торги',on_request:'Цена по запросу',unverified:'Условная цена',short_term:'Краткосрочная аренда'};
const personalKey='rema.market.2', uid=r=>r.site+'-'+r.ext;
const filterKeys=['op','district','site','type','purpose','age','search','matchMode','polygonValue'];
let prefs={stars:[],filters:[],reviews:{},read:{}}, heat=false;
function localWarning(){
 $('summaryBar').replaceChildren(el('p','Хранилище браузера недоступно. Личные настройки действуют до закрытия страницы.','pad warnText'))
}
try{
 let p=JSON.parse(localStorage.getItem(personalKey)||'null');
 if(p&&Array.isArray(p.stars)&&Array.isArray(p.filters)&&p.reviews&&p.read)prefs=p
}catch{localWarning()}
function persist(){
 try{localStorage.setItem(personalKey,JSON.stringify(prefs))}catch{localWarning()}
}
const raw=new Map(),indexById=new Map();
for(let r of data.rows){
 if(r.estimate)r.tags.push('valued');
 if(r.estimate?.bargain)r.tags.push('priced_high');
 if(r.insights?.conflicts?.length)r.tags.push('disputed');
 if(r.insights?.photo_issues?.length)r.tags.push('photo_check');
 raw.set(r.id,{...r,tags:[...r.tags]});indexById.set(r.id,r)
}
function revision(r){
 return JSON.stringify([r.address,r.area,r.price,r.price_state,r.basis,r.period,r.op,r.lat,r.lon,r.flags,r.similar,
   r.damaged,r.geo_issue,r.history.find(x=>x[1]==='conflict'),...(r.decision?[r.decision]:[])])
}
function applyPersonal(r){
 const x=raw.get(r.id), rev=prefs.reviews[uid(x)];
 Object.assign(r,x,{tags:[...x.tags],reviewed:false});
 if(!x.review_kind)delete r.review_kind;
 if(prefs.journal?.[uid(r)]?.text||prefs.journal?.[uid(r)]?.status)r.tags.push('notes');
 if(rev&&rev.stamp===revision(x)){
  r.reviewed=true;
  const kindOnly=Object.keys(rev.values).length===1&&rev.values.review_kind;
  if(!kindOnly){r.tags=r.tags.filter(k=>k!=='check');r.tags.push('done')}
  Object.assign(r,rev.values);
  if(!kindOnly&&Object.keys(rev.values).length){
   delete r.estimate;delete r.income;delete r.duration;
   delete r.liquidity;delete r.price_path;delete r.brief;delete r.valuation_conflict;delete r.drop_chance;
   r.tags=r.tags.filter(k=>!['real_drop','rebound','valuation_conflict'].includes(k));
   r.tags=r.tags.filter(k=>k!=='valued'&&k!=='priced_high');
   if('address' in rev.values)delete r.building
  }
  if(r.period)r.tags=r.tags.filter(k=>!['missing_period','period_hint'].includes(k));
  if(['price','area','basis','period'].some(k=>k in rev.values)){
   const b=r.basis==='total'?r.area:r.basis==='per_sqm'?1:null;
   const period=r.op==='sale'||r.period==='month'?1:r.period==='year'?12:null;
   r.unit=!r.lots&&b&&period&&r.price>1&&(!priceLabels[r.price_state]||'price' in rev.values)?r.price/b/period:null;
   r.tags=r.tags.filter(k=>k!=='deal');
   r.gap=r.unit&&r.reference?(1-r.unit/r.reference)*100:null;
   if(eligible(r)&&r.gap>=20&&r.gap<80)r.tags.push('deal')
  }
 }
 if(prefs.stars.includes(uid(r)))r.tags.push('fav')
}
for(let r of data.rows)applyPersonal(r);
function star(r){
 let yes=r.tags.includes('fav'), n=button(yes?'★':'☆',()=>{
  prefs.stars=yes?prefs.stars.filter(v=>v!==uid(r)):[...prefs.stars,uid(r)];
  persist();applyPersonal(r);refresh();if($('detail').open)openOffer(r)
 },'star');
 n.title=yes?'Убрать из избранного':'Добавить в избранное';n.setAttribute('aria-label',n.title);return n
}
const filterState=()=>({category,...Object.fromEntries(filterKeys.map(k=>[k,$(k).value]))});
function matches(r,f){
 return ['category','op','site','district','type','purpose'].every(k=>!f[k]||f[k]===(k==='purpose'?r.purpose||'Не определено':r[k]))&&(!f.age||r.hours>=Number(f.age))
  &&withinBounds(r,f)&&inPolygon(r,f.polygonValue)&&(!f.search||(f.matchMode==='semantic'?semanticMatch(r,f.search):searchQuery(f.search).matches(r)))
}
function savedFilters(){
 let s=$('saved');s.length=1;
 prefs.filters.forEach((f,i)=>s.add(new Option(f.name,String(i))));
 $('forget').hidden=true
}
savedFilters();
$('saveFilter').onclick=()=>{
 let name=prompt('Название фильтра и подписки на новые объявления и снижение цены');
 if(!name?.trim())return;
 prefs.filters.push({name:name.trim().slice(0,60),fields:filterState(),tab});
 persist();savedFilters();$('saved').value=String(prefs.filters.length-1);$('forget').hidden=false;refresh()
};
$('saved').onchange=()=>{
 const f=prefs.filters[$('saved').value];$('forget').hidden=!f;
 if(!f)return;
 const inferred=f.fields.type&&data.rows.find(r=>r.type===f.fields.type)?.category;
 selectCategory(f.fields.category||inferred||category);
 for(let k of filterKeys){
  if($(k).options&&f.fields[k]&&![...$(k).options].some(o=>o.value===f.fields[k]))$(k).add(new Option(f.fields[k],f.fields[k]));
  $(k).value=f.fields[k]||''
 }
 stopPicking();stopPolygon();$('advanced').open=boundKeys.some(k=>f.fields[k]);tab=f.tab;refresh()
};
$('forget').onclick=()=>{
 if($('saved').value==='')return;
 prefs.filters.splice(Number($('saved').value),1);persist();savedFilters();refresh()
};
function eventsForMe(){
 const events=[];
 for(let r of data.rows){
  let filters=prefs.filters.filter(f=>matches(r,f.fields)&&(f.tab==='all'||r.tags.includes(f.tab)));
  let changes=r.tags.filter(t=>['new','drop','returned','removed','repost','edit','check'].includes(t));
  if(!changes.length||(!r.tags.includes('fav')&&(!filters.length||!changes.some(t=>['new','drop','repost','returned'].includes(t)))))continue;
  const token=JSON.stringify([changes,r.history[0],r.price,r.area,r.price_state]);
  if(prefs.read[uid(r)]!==token)events.push({r,token,why:changes.map(t=>labels[t]).join(', '),names:filters.map(f=>f.name).join(' · ')})
 }
 return events
}
function unread(){let count=eventsForMe().length;$('inbox').textContent='Мои уведомления · '+count;$('inbox').classList.toggle('on',count>0);$('inbox').style.color=count?'white':''}
function modal(title){
 $('detail').classList.remove('comparison');
 $('dialogTitle').textContent=title;let d=$('dialogContent');d.replaceChildren();
 if(!$('detail').open)$('detail').showModal();$('detail').scrollTop=0;return d
}
$('closeDialog').onclick=()=>$('detail').close();
$('inbox').onclick=()=>{
 let d=modal('Мои уведомления'), list=eventsForMe();
 d.append(el('div','Здесь появляются изменения избранного и совпадения с сохранёнными фильтрами при открытии обновлённого отчёта.','section'));
 if(!list.length)d.append(el('p','Новых событий нет.','section'));
 for(let {r,why,names} of list){
  let box=el('div',null,'section');
  box.append(button((r.address||r.title)+' · '+price(r),()=>openOffer(r),'link'),el('p',why),el('small',names||'Избранное'));d.append(box)
 }
 if(list.length)d.append(button('Отметить все прочитанными',()=>{
  for(let {r,token} of list)prefs.read[uid(r)]=token;persist();unread();$('detail').close()
 },'on pad'))
};
function pendingReviews(){
 const items=[];
 for(const x of raw.values()){
  const rev=prefs.reviews[uid(x)];
  if(!x.active||!x.revision||!rev||rev.stamp!==revision(x))continue;
  const values={};
  for(const k of ['price','area','address','basis','period','lat','lon','review_kind']){
   if(k==='review_kind'&&!(rev.values.review_kind||x.review_kind))continue;
   if((k==='lat'||k==='lon')&&x.geo_provider?.startsWith('cadastre_')){
    if('lat' in rev.values||'lon' in rev.values)values[k]=rev.values[k]??x[k];
    continue
   }
   const v=k in rev.values?rev.values[k]:x[k];
   if(v!==(x.original||x)[k]||(k==='price'&&k in rev.values))values[k]=v
  }
  items.push({id:x.id,site:x.site,ext:x.ext,revision:x.revision,decision:x.decision,values})
 }
 return items
}
$('decisions').onclick=()=>{
 const d=modal('Решения в БД'),box=el('div',null,'section'),items=pendingReviews();
 d.append(box);
 box.append(el('h3','Готово к передаче · '+items.length));
 if(!data.rows.some(x=>x.revision))box.append(el('p','Для экспорта нужен новый отчёт из базы данных.','warnText'));
 box.append(el('p','Сохраните исправления или подтвердите данные в карточке. Выгружаются только решения по активным объявлениям текущей версии. Файл передайте оператору базы.'));
 for(let i=0;i<items.length;i+=500){
  const batch=items.slice(i,i+500),name='rema-reviews-'+data.date+'-'+(i/500+1)+'.json';
  box.append(button('Скачать JSON · '+batch.length,()=>{
   const file=new Blob([JSON.stringify({format:'rema-reviews-v1',items:batch})],{type:'application/json'});
   const a=el('a');a.href=URL.createObjectURL(file);a.download=name;box.append(a);a.click();a.remove();
   setTimeout(()=>URL.revokeObjectURL(a.href),60000)
  },'on'),el('p',null,'hint'));
  box.append(el('code','rema.bat --apply-reviews "'+name+'"'),el('p'))
 }
 box.append(el('p','Запустите команду в каталоге парсера, указав путь к файлу. После импорта откройте обновлённый отчёт. Если версия изменилась, вся пачка будет отклонена.'),
  el('p','Для отмены последнего решения замените 123 на его номер из карточки.'),el('code','rema.bat --undo-review 123'));
 for(const item of items)box.append(el('p'),button(item.site+' · '+item.ext,()=>openOffer(indexById.get(item.id)),'link'))
};
function openOffer(r){
 const x=raw.get(r.id),d=modal(r.site+' · '+r.ext);
 recordView(r);
 function part(label){
  let n=el('div',null,'section');n.append(el('h3',label));d.append(n);return n
 }
 let h=part(r.title||r.type);
 h.append(star(r),external(r),el('p',r.address),el('b',price(r)+'  ·  '+surface(r)),el('p','В базе с '+(r.first||'—')+' · проверка '+r.checked,'hint'));
 offerActions(h,r);
 const accuracy=accuracyCard(r);
 if(accuracy)h.append(accuracy);
 if(r.brief)h.append(el('p',r.brief,'periodHint'));
 if(r.tags.includes('missing_period')){
  const b=el('div',null,'periodHint'),hint=r.rent_hint;
  b.append(el('b','Период аренды не указан · '+fmt(r.price,2)+' ₽'+(r.basis==='per_sqm'?'/м²':'')));
  if(hint){
   b.append(el('p','Предположение · '+val(hint.period)));
   if(hint.source==='enhanced'){
    b.append(el('p',hint.reason));relatedLinks(b,hint.ids);
   }else if(hint.source==='duplicate'){
    const source=indexById.get(hint.id);
    if(source)b.append('У совпадающего объявления такие же адрес, площадь и цена. ',button(source.site+' · '+source.ext,()=>openOffer(source),'link'))
   }else if(hint.source==='peers'){
    b.append(el('p','Из двух вариантов только этот попадает в средние 50% ставок по району. Аналогов '+hint.count+' · медиана '+fmt(hint.median*divisor(r.category),2)+' '+units(r.category,r.op)+'. Это косвенный признак.'))
   }else b.append(el('p',hint.source==='rate'?'Сумма подтверждается ставкой с известным периодом.':'В описании указана соответствующая сумма или ставка с периодом.'));
   b.append(el('p','Проверьте условия на площадке. Подсказка не участвует в расчёте медианы.'));
   if(!r.suggestions?.period)b.append(button('Подставить в форму',()=>{
    inputs.period.value=hint.period;inputs.period.focus();inputs.period.scrollIntoView({block:'center'});
    status.textContent='Период подставлен. После проверки нажмите «Сохранить исправления».'
   },'on'));
   if(!r.suggestions?.period)addFeedback(b,r,'period')
  }else b.append(el('p','Недостаточно данных. Уточните период в карточке источника. До уточнения цена исключена из медианы.'));
  h.append(b)
 }
 if(r.repost)h.append(el('p','Предыдущий ID на площадке · '+r.repost));
 if(r.stale)h.append(el('p',labels.stale+' · '+r.hours+' ч с последней проверки','warnText'));
 if(r.price_issue)h.append(el('p',r.price_issue+'. Исключено из аналитики до проверки.','warnText'));
 if(r.price_check){
  const c=r.price_check;
  h.append(el('p','Сумма '+fmt(c.total,2)+' ₽ · по ставке и площади '+fmt(c.expected,2)+' ₽'+(c.period?' · '+val(c.period):''),c.status==='conflict'?'warnText':'hint'))
 }
 if(r.category===categories.land)h.append(el('p','Назначение · '+(r.purpose||'не определено')+' · исходный тип · '+r.type,'hint'));
 if(r.geo_provider?.startsWith('cadastre_')&&r.lat===x.lat&&r.lon===x.lon)h.append(el('p','Координаты по кадастровому номеру · '+(r.geo_provider==='cadastre_csv'?'локальный справочник':'подтверждённая точка в базе'),'hint'));
 else if(r.geo_provider&&r.lat===r.ref_lat&&r.lon===r.ref_lon)h.append(el('p',r.geo_provider==='local_exact'?'Координаты перенесены с подтверждённого адреса дома':'Источник координат · '+r.geo_provider,'hint'));
 if(priceLabels[x.price_state])h.append(el('p','На площадке · '+priceLabels[x.price_state],'warnText'));
 if(r.reference)h.append(el('p','Медиана '+fmt(r.reference*divisor(r.category),2)+' '+units(r.category,r.op)+' · аналогов '+r.peers+' · тот же район и '+(r.category===categories.land?'назначение':'тип')+', площадь от 67 до 150%'));
 if(r.pictures?.length){
  let g=el('div',null,'gallery');
  for(let rel of r.pictures){
   if(!/^(ru09|avito|cian)\/\d{2}\/\d+\/(photo-\d{2}\.webp|screenshot\.png)$/.test(rel))continue;
   const path='../../media/'+rel, a=link('',path),img=el('img');
   img.alt=rel.endsWith('png')?'Снимок страницы':'Фото объекта';img.loading='lazy';
   img.onerror=()=>{a.remove();if(!g.childElementCount)g.replaceChildren(el('small','Нет доступа к файлам медиаархива.'))};
   img.src=path;a.append(img);g.append(a)
  }
  h.append(g)
 }
 reviewEvidence(part,r);
 evidenceSections(part,r);
 if(r.members?.length){
  const group=part('Единый объект · '+r.members.length+' объявлений');
  for(const id of r.members){
   const m=indexById.get(id);if(!m)continue;
   const line=el('p'),label=m.site+' · '+m.ext;
   line.append(m===r?el('b',label):button(label,()=>openOffer(m),'link'),
    ' · '+price(m)+' · '+surface(m)+' · '+m.address+(m.tags.includes('transient')?' · временно недоступно':!m.active?' · снято':m.stale?' · устарело':m.price_issue?' · проверить цену':''));
   group.append(line)
  }
 }
 if(r.exposure){
  const e=r.exposure,a=r.market_age,b=part('Экспозиция · '+(a?.days??r.days)+' дн.');
  if(a)b.append(el('p',a.start+' — '+a.through+' · публикаций '+a.editions+' · периодов показа '+a.intervals+' · перерывы '+fmt(a.pause,2)+' дн.'),
   el('small','Сумма периодов до последней проверки. Подтверждённые перерывы исключены, пересекающиеся размещения учтены один раз. Время снятия определено по проверке.'));
  b.append(el('p','Снижений цены '+e.drops+' · возвратов '+e.returns));
  if(e.typical!=null)b.append(el('p','Медиана среди активных объектов того же типа и сделки в городе · '+fmt(e.typical,1)+' дн.','hint'))
 }
 if(r.seller){
  const s=r.seller,b=part('Продавец · '+s.role);
  b.append(el('p',s.basis+(s.confidence?' · уверенность '+s.confidence+'%':'')));
  if(s.total!=null)b.append(el('p','На этой площадке с '+s.since+' · всего '+s.total+' · активных '+s.active+' · перепубликаций '+s.reposts))
 }
 if(r.vision?.plan){
  const plan=r.vision.plan,b=part('Планировка · предположение');
  b.append(el('p','Фото № '+plan.photo+' · уверенность '+plan.confidence+'% · '+r.vision.model,'hint'));
  if(plan.area_m2)b.append(el('p','Площадь по плану · '+fmt(plan.area_m2,2)+' м²'));
  if(plan.floor!=null)b.append(el('p','Этаж · '+plan.floor));
  if(plan.floors_total!=null)b.append(el('p','Этажей в здании · '+plan.floors_total));
  for(const [i,v] of (plan.rooms||[]).entries())b.append(el('p','Помещение '+(i+1)+(v.area_m2?' · '+fmt(v.area_m2,2)+' м²':'')+(v.length_m?' · '+fmt(v.length_m,2)+' × '+fmt(v.width_m,2)+' м':'')));
  b.append(el('small','Сверьте с чертежом. Эти значения не меняют данные объявления.'))
 }
 if(r.vision?.features&&Object.keys(r.vision.features).length){
  const b=part('Предположения по фотографиям · '+r.vision.model);
  const names={finish:'Отделка',condition:'Состояние ремонта',grade:'Категория отделки',shop_windows:'Витрины',gates:'Ворота',separate_entrance:'Отдельный вход'};
  for(const [k,f] of Object.entries(r.vision.features))b.append(el('p',names[k]+' · '+val(f.value)+' · фото № '+f.photo+' · уверенность '+f.confidence+'%'));
  b.append(el('small','Выводы локальной модели требуют подтверждения.'))
 }
 if(r.similar?.length){
  let related=part('Совпали как минимум две разные фотографии');
  for(let id of r.similar){
   let b=indexById.get(id);if(!b)continue;
   related.append(button(b.site+' · '+b.ext+' · '+b.address,()=>openOffer(b),'link'));
   let pairs=r.photo_matches?.find(m=>m.id===id)?.photos;
   if(pairs?.length)related.append(el('small',' · номера фото '+pairs.map(p=>p.join(' ↔ ')).join(', ')));
   related.append(el('br'))
  }
  related.append(el('small','Сходство фотографий требует проверки. Объявления не объединены автоматически.'))
 }
 let check=part('Качество исходных данных · '+(x.score??'—')+' / 100');
 check.append(el('small','Оценка полноты и согласованности, не вероятность сделки. Каждый штраф вычитается из 100.'));
 for(let [why,points] of Object.entries(x.reasons||{}))check.append(el('div','−'+points+'  '+why));
 changes(check,x.flags);
 for(let [t,k,fields] of x.history)if(k==='conflict'){check.append(el('b','Площадка → Qwen · '+t));changes(check,fields);break}
 if(x.decisions?.length){
  const b=part('Решения в БД · '+x.decisions.length);
  const fields=v=>Object.entries(v).map(([k,a])=>(keys[k]||k)+' '+val(a)).join(' · ');
  if(x.original)b.append(el('p','На площадке · '+fields(x.original),'hint'));
  for(const [id,date,values,undo] of x.decisions)b.append(el('p','№ '+id+' · '+date+' · '+(undo?'Отмена № '+undo:fields(values)||'Подтверждено')+(id===x.decision&&x.approved?' · действует':'')))
 }
 let form=part('Ручная проверка'),inputs={},grid=el('div',null,'review'),status=el('div');status.id='reviewStatus';
 for(let [k,label] of Object.entries({price:'Цена, ₽'+(x.basis==='per_sqm'?'/м²':'')+(x.period?' · '+val(x.period):''),area:'Площадь, м²',address:'Адрес',lat:'Широта',lon:'Долгота'})){
  let l=el('label',label),n=inputs[k]=el('input');n.id='fix-'+k;
  n.value=k==='price'&&priceLabels[x.price_state]&&r.unit==null?'':r[k]??'';n.maxLength=220;
  if(k!=='address')n.inputMode='decimal';l.append(n);grid.append(l)
 }
 for(let [k,label,options] of [['basis','Единица цены',{total:'За объект',per_sqm:'За м²'}],['period','Период аренды',{month:'Месяц',year:'Год'}]]){
  if(k==='period'&&x.op!=='rent')continue;
  let l=el('label',label),s=inputs[k]=el('select');s.id='fix-'+k;s.add(new Option('Не указано',''));
  for(let [v,name] of Object.entries(options))s.add(new Option(name,v));
  s.value=r[k]||'';l.append(s);grid.append(l)
 }
 const choices=data.reviewKinds?.[r.category];
 if(choices?.length){
  const label=el('label',r.category===categories.land?'Назначение для обучения':'Тип для обучения'),s=inputs.review_kind=el('select');s.id='fix-review_kind';
  s.add(new Option('Без новой метки',''));for(const name of choices)s.add(new Option(name,name));
  s.value=r.review_kind||'';label.append(s);grid.append(label)
 }
 form.append(el('p','Правки сохраняются в этом браузере. Для передачи оператору откройте «Решения в БД» вверху отчёта. Исходные данные сохраняются.','hint'),grid);
 if(r.reviewed)form.append(el('p','Проверено · исходные данные '+[x.price,x.area,x.address,x.lat,x.lon].map(val).join(' · ')));
 let actions=el('nav');
 function commit(values){
  recordOutcomes(x,values);
  if(values)prefs.reviews[uid(x)]={stamp:revision(x),values};else delete prefs.reviews[uid(x)];
  persist();applyPersonal(r);$('detail').close();refresh()
 }
 actions.append(button('Подтвердить данные',()=>commit({})),button('Сохранить исправления',()=>{
  let values={};
  for(let [k,n] of Object.entries(inputs)){
   let s=n.value.trim();
   if(k==='price'&&priceLabels[x.price_state]){if(!s)continue}
   else if(s===String(x[k]??''))continue;
   if(k==='review_kind'){if(s)values[k]=s;continue}
   if(k==='basis'||k==='period'){
    if(!s){status.textContent='Укажите единицу цены или период';n.focus();return}
    values[k]=s;continue
   }
   let v=k==='address'?s:Number(s.replace(',','.'));
   if(!s||(k!=='address'&&(!Number.isFinite(v)||(k==='lat'?Math.abs(v)>85:k==='lon'?Math.abs(v)>180:v<=0)))){
    status.textContent='Проверьте значение поля «'+n.parentElement.firstChild.textContent+'»';n.focus();return
   }
   values[k]=v
  }
  if(((values.lat??x.lat)==null)!==((values.lon??x.lon)==null)){status.textContent='Укажите обе координаты';return}
  if('price' in values&&(!inputs.basis.value||(x.op==='rent'&&!inputs.period.value))){
   status.textContent='Укажите единицу цены и период аренды, если применимо';return
  }
  commit(values)
 },'on'));
 if(r.reviewed)actions.append(button('Отменить решение',()=>commit(null)));
 form.append(actions,status);
 journalSection(part,r);
 let quotes=part('История цен · '+(x.prices||[]).length);
 for(let [t,v,b,p] of x.prices||[])quotes.append(el('div',t+'   ·   '+fmt(v,2)+' ₽'+(b==='per_sqm'?'/м²':'')+(p?' · '+val(p):'')));
 let edits=part('История изменений · '+x.history.length);
 for(let [t,k,fields] of x.history){edits.append(el('b',t+' · '+labels[k]));changes(edits,fields)}
}

function drawTrends(){
 const c=$('trend'),ctx=c.getContext('2d'),dpr=window.devicePixelRatio||1,w=c.clientWidth,h=c.clientHeight;
 let op=$('op').value,k=$('metric').value,period=Number($('period').value),last=Date.parse(data.date),day=86400000;
 c.width=w*dpr;c.height=h*dpr;ctx.scale(dpr,dpr);ctx.font='12px Segoe UI';
 c.title='';c.onmousemove=null;
 let series=Object.entries(data.trends||{}).map(([d,v])=>[Date.parse(d),v.by_category?.[category]?.[op]?.[k]])
  .filter(([t,y])=>t>last-period*day&&Number.isFinite(y)).sort((a,b)=>a[0]-b[0]);
 $('trendHint').textContent=segmentName(category)+' · '+$('op').selectedOptions[0].text+(k==='unit'?' · '+units():'')+' · все районы и площадки · наблюдений '+series.length+' из '+period;
 ctx.fillStyle='#496478';
 if(!series.length){ctx.fillText('Нет наблюдений за этот период',6,78);return}
 let values=series.map(x=>x[1]),min=Math.min(...values),max=Math.max(...values);
 if(min===max){min=Math.max(0,min-1);max+=1}
 const X=t=>85+(w-109)*(1-(last-t)/day/(period-1)),Y=y=>h-32-(h-55)*(y-min)/(max-min);
 const date=t=>new Date(t).toLocaleDateString('ru-RU',{day:'2-digit',month:'2-digit',timeZone:'UTC'});
 for(let v of [min,(min+max)/2,max]){
  ctx.fillText(fmt(v,1),2,Y(v)+4);ctx.strokeStyle='#e3ecf2';ctx.beginPath();ctx.moveTo(81,Y(v));ctx.lineTo(w-14,Y(v));ctx.stroke()
 }
 ctx.fillText(date(last-day*(period-1)),78,h-6);ctx.fillText(date(last),w-45,h-6);
 ctx.strokeStyle='#087a73';ctx.fillStyle='#087a73';ctx.lineWidth=2;let prev;
 for(let [t,v] of series){
  let x=X(t),y=Y(v);
  if(prev&&t-prev[0]===day){ctx.beginPath();ctx.moveTo(X(prev[0]),Y(prev[1]));ctx.lineTo(x,y);ctx.stroke()}
  ctx.beginPath();ctx.arc(x,y,series.length<50?4:2,0,Math.PI*2);ctx.fill();prev=[t,v]
 }
 if(series.length===1){ctx.fillStyle='#536979';ctx.fillText('Первый день наблюдений',87,46)}
 c.onmousemove=e=>{
  let best=series.reduce((a,b)=>Math.abs(X(a[0])-e.offsetX)<Math.abs(X(b[0])-e.offsetX)?a:b);
  c.title=date(best[0])+' · '+fmt(best[1],2)+(k==='count'?' объектов':' '+units())
 }
}
$('period').onchange=drawTrends;$('metric').onchange=drawTrends;new ResizeObserver(drawTrends).observe($('trend'));
function heatmap(context,X,Y,w,h){
 let cells=new Map(), unique=new Set();
 for(let r of points){
  if(!eligible(r)||!r.unit||unique.has(r.grp||r.id))continue;
  const x=X(r.lon),y=Y(r.lat);if(x<0||y<0||x>w||y>h)continue;
  unique.add(r.grp||r.id);
  let k=Math.floor(x/48)+','+Math.floor(y/48);
  if(!cells.has(k))cells.set(k,[]);cells.get(k).push(r)
 }
 let rates=[...cells.values()].map(g=>median(g.map(rate))).sort((a,b)=>a-b);
 let low=rates[Math.floor(.1*rates.length)],high=rates[Math.floor(.9*rates.length)];
 $('legend').textContent=rates.length?'Медиана в ячейке · синий до '+fmt(low)+' · красный от '+fmt(high)+' '+units():'Нет сопоставимых цен на видимом участке';
 for(let [key,a] of cells){
  let [i,j]=key.split(',').map(Number),x=i*48+24,y=j*48+24,v=median(a.map(rate));
  let f=high===low ? .5 : Math.min(1,Math.max(0,(v-low)/(high-low)));
  context.fillStyle='hsl('+(211-205*f)+' 63% 41%)';context.fillRect(x-23,y-23,46,46);
  context.fillStyle='white';context.font='600 11px Segoe UI';
  context.fillText(v>=1000?fmt(v/1000,1)+' тыс':fmt(v,1),x,y-6,43);
  context.font='10px Segoe UI';context.fillText('× '+a.length,x,y+9,42);
  targets.push({x,y,width:46,height:46,a})
 }
}
$('heat').onclick=()=>{heat=!heat;$('heat').classList.toggle('on',heat);$('legend').hidden=!heat;draw()};
if(data.archive?.capacity){
 let a=data.archive,gb=x=>fmt(x/1073741824,2)+' ГБ';
 let section=$('archiveStatus');section.className='panel pad';
 section.append(el('h3','Медиаархив · '+gb(a.size)+' · свободно '+gb(a.free)+' из '+gb(a.capacity)));
 section.append(el('p','Совпадений файлов '+a.duplicates+' ('+gb(a.duplicate_bytes)+') · не читаются '+a.broken+' · ошибок доступа '+a.errors+' · ожидают проверки '+a.pending));
 section.append(link('Журнал диагностики архива','media-audit.json'))
}
if(data.monitoring)$('archiveStatus').append(el('p'),link('Контроль качества','quality-monitor.json'),' · ',link('Время этапов','timings.json'));
