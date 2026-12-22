// Все условия применяются также к сохранённым поискам и локальным уведомлениям.
function total(r){
 if(r.unit>0&&r.area>0)return Math.round(r.unit*r.area*100)/100;
 if(r.basis!=='total'||!(r.price>1)||priceLabels[r.price_state])return null;
 if(r.op==='sale'||r.period==='month')return r.price;
 return r.period==='year'?r.price/12:null
}
const amount=(r,n)=>n==null?'—':fmt(n,2)+' ₽'+(r.op==='rent'?' / мес.':'');
const limits={budget:'Бюджет, ₽',area:'Площадь, м²',floor:'Этаж',power:'Мощность, кВт',yield:'Доходность, %',radius:'Радиус, км'};
const boundKeys=['center'];
for(const [field,title] of Object.entries(limits)){
 const wrapper=el('label',title),pair=el('div');
 for(let suffix of field==='radius'?['Max']:['Min','Max']){
  const n=el('input');n.id=field+suffix;n.type='number';n.step=field==='floor'?'1':'any';
  if(field!=='floor')n.min='0';
  n.placeholder=suffix==='Min'?'от':'до';n.setAttribute('aria-label',title+' '+n.placeholder);
  pair.append(n);boundKeys.push(n.id)
 }
 wrapper.append(pair);$('bounds').append(wrapper)
}
filterKeys.push(...boundKeys);
function centerOf(f){
 if(!f.center)return null;
 const [lat,lon]=f.center.split(',').map(Number);
 return pinned({lat,lon})?{lat,lon}:null
}
function km(r,c){
 const rad=Math.PI/180,dy=(r.lat-c.lat)*rad/2,dx=(r.lon-c.lon)*rad/2;
 const a=Math.sin(dy)**2+Math.cos(r.lat*rad)*Math.cos(c.lat*rad)*Math.sin(dx)**2;
 return 12742*Math.asin(Math.sqrt(Math.min(1,a)))
}
function bounded(x,min,max){
 return (!min&&!max)||(Number.isFinite(x)&&(!min||x>=Number(min))&&(!max||x<=Number(max)))
}
function withinBounds(r,f){
 if(!bounded(total(r),f.budgetMin,f.budgetMax)||!bounded(r.area,f.areaMin,f.areaMax)
   ||!bounded(r.floor,f.floorMin,f.floorMax)||!bounded(r.power,f.powerMin,f.powerMax)
   ||!bounded(r.income?.yield_pct,f.yieldMin,f.yieldMax))return false;
 if(!f.radiusMax)return true;
 const center=centerOf(f);
 return !!center&&pinned(r)&&!r.geo_issue&&km(r,center)<=Number(f.radiusMax)
}
let picking=false;
function stopPicking(){
 picking=false;$('map').style.cursor='';$('pickCenter').classList.remove('on');
 $('pickCenter').textContent='Выбрать центр на карте'
}
function setCenter(lat,lon){
 if(!pinned({lat,lon}))return;
 stopPicking();$('center').value=lat.toFixed(6)+','+lon.toFixed(6);
 if(!$('radiusMax').value)$('radiusMax').value='1';
 $('advanced').open=true;refresh()
}
$('pickCenter').onclick=()=>{
 if(picking){stopPicking();refresh();return}
 picking=true;$('map').style.cursor='crosshair';$('pickCenter').classList.add('on');
 $('pickCenter').textContent='Отменить выбор';refresh();$('map').scrollIntoView({block:'center'})
};
$('clearCenter').onclick=()=>{stopPicking();$('center').value='';$('radiusMax').value='';refresh()};
function drawRadius(ctx,X,Y){
 const f=filterState(),c=centerOf(f);
 if(!c||!f.radiusMax||picking)return;
 const x=X(c.lon),y=Y(c.lat),r=Number(f.radiusMax)*scale/(111.195*Math.cos(c.lat*Math.PI/180));
 if(!Number.isFinite(r)||r<=0)return;
 ctx.save();ctx.strokeStyle='#006f6d';ctx.fillStyle='#00878313';ctx.lineWidth=2;
 ctx.beginPath();ctx.arc(x,y,r,0,Math.PI*2);ctx.fill();ctx.stroke();
 ctx.fillStyle='#9a4413';ctx.beginPath();ctx.arc(x,y,5,0,Math.PI*2);ctx.fill();ctx.restore()
}

// Словарь смысловых групп. Условия «без …» требуют прямого отрицания.
// Неизвестные слова остаются обязательными для текстового поиска.
const normalize=s=>String(s??'').toLowerCase().replaceAll('ё','е').replace(/\s+/g,' ').trim();
const searchTerms=[
 [/^(?:склад|ангар|логистич)/,'склад',/склад|ангар|логистич/],
 [/^(?:офис|кабинет)/,'офис',/офис|кабинет/],
 [/^(?:торгов|магазин|ритейл)/,'торговля',/торгов|магазин|ритейл/],
 [/^(?:производств|цех)/,'производство',/производств|цех/],
 [/^(?:участ|земл)/,'земля',/участ|земл/],
 [/^(?:отаплив|отопл|тепл)/,'отопление','heating'],
 [/^ворот/,'ворота','gates'],[/^(?:парков|стоянк)/,'парковка','parking'],
 [/^вход/,'отдельный вход','separate_entrance'],[/^витрин/,'витрины','shop_windows'],
 [/^вод(?:а|ы|ой|оснаб)/,'вода','water'],[/^канализац/,'канализация','sewer'],
 [/^вентиляц/,'вентиляция','ventilation'],[/^электр/,'электричество','electricity'],
 [/^охран/,'охрана','security'],[/^пандус/,'пандус','loading'],
 [/^кондицион/,'кондиционер','air_conditioning']
];
const queryCache=new Map();
function searchQuery(value){
 const key=normalize(value);
 if(queryCache.has(key))return queryCache.get(key);
 const tests=[],notes=[],words=[];
 const q={notes,words};
 let text=key.replace(/(\d)\s+(?=\d{3}(?!\d))/g,'$1').replace(/(\d),(\d)/g,'$1.$2');
 if(/(?:^| )(?:снять|сдам|сдается|аренд[а-я]*|в месяц|за месяц|\/мес)/.test(text))q.op='rent';
 else if(/(?:^| )(?:продаж[а-я]*|продам|купить|продается)/.test(text))q.op='sale';
 if(q.op){
  notes.push(val(q.op));
  text=text.replace(/(?:^|\s)(?:снять|сдам|сдается|аренд[а-я]*|в месяц|за месяц|продаж[а-я]*|продам|купить|продается)(?=$|[\s,.])/g,' ').replace(/\/мес(?:яц)?\.?/g,' ')
 }
 text=text.replace(/(?:^|\s)(до|от|не более|не менее|дешевле|дороже|≤|≥)\s*(\d+(?:\.\d+)?)\s*(тыс[а-я]*|миллион[а-я]*|млн|трлн|млрд|кв\.?\s*м|м²|м2|сот[а-я]*|га|квт|этаж[а-я]*|%|руб[а-я]*|₽)?\.?\s*(?:руб[а-я]*\.?|₽)?(?=$|[\s,])/g,
  (_,bound,n,u='')=>{
   const high=['до','не более','дешевле','≤'].includes(bound);
   let field='budget',v=Number(n);
   if(/^(кв\.? *м|м²|м2|сот|га)/.test(u)){field='area';v*=u==='га'?10000:u.startsWith('сот')?100:1}
   else if(u==='квт')field='power';
   else if(u.startsWith('этаж'))field='floor';
   else if(u==='%')field='yield';
   else if(u.startsWith('тыс'))v*=1000;
   else if(u.startsWith('миллион')||u==='млн')v*=1e6;
   else if(u==='млрд')v*=1e9;
   else if(u==='трлн')v*=1e12;
   tests.push(r=>{let x=field==='budget'?total(r):field==='yield'?r.income?.yield_pct:r[field];return Number.isFinite(x)&&(high?x<=v:x>=v)});
   notes.push(limits[field]+' '+(high?'≤ ':'≥ ')+fmt(v,2));return ' '
  });
 let negative=false,negatedList=false;
 for(const word of text.split(/[^а-яa-z0-9]+/).filter(Boolean)){
  if(word==='без'||word==='нет'){negative=true;negatedList=true;continue}
  if(word==='с'||word==='со'){negative=false;negatedList=false;continue}
  if(word==='и'&&negatedList){negative=true;continue}
  if(/^(?:в|на|для|с|со|и|площадью|мощностью|отдельн[а-я]*|помещени[ея]|нуж[а-я]*|ищу)$/.test(word))continue;
  const entry=searchTerms.find(([pattern])=>pattern.test(word));
  if(!entry){words.push(word);negative=false;negatedList=false;continue}
  const [,label,test]=entry,positive=!negative;
  if(test instanceof RegExp){
   q.category=label==='земля'?categories.land:categories.commercial;
   tests.push(r=>test.test(normalize([r.type,r.title,r.category].join(' ')))===positive)
  }else{
   tests.push(r=>{
    const i=r.insights;
    if(i?.conflicts?.length&&i.conflicts.some(msg=>normalize(msg).includes(label.slice(0,5))))return false;
    return (test==='separate_entrance'?r.entrance??i?.signals?.[test]:i?.signals?.[test])===positive
   })
  }
  notes.push((negative?'без · ':'')+label);negative=false
 }
 q.required=r=>(!q.op||q.op===r.op)&&tests.every(t=>t(r));
 q.matches=r=>{
  if((q.op&&q.op!==r.op)||tests.some(test=>!test(r)))return false;
  if(!words.length)return true;
  const i=r.insights;
  const hay=normalize([r.ext,r.address,r.title,r.type,r.district,r.zone,r.purpose,i?.condition,i?.finish].join(' '));
  return words.every(w=>hay.includes(w))
 };
 if(queryCache.size>=80)queryCache.clear();
 queryCache.set(key,q);return q
}
function inferSegment(){
 const q=searchQuery($('search').value);
 if(q.op)$('op').value=q.op;
 if(q.category&&q.category!==category)selectCategory(q.category)
}
function describeQuery(f){
 const q=searchQuery(f.search),notes=[...q.notes];
 if(q.notes.length&&q.words.length)notes.push('текст · '+q.words.join(' '));
 if(q.op&&f.op!==q.op)notes.push('выбран другой вид сделки');
 const used=boundKeys.filter(k=>k!=='center'&&f[k]);
 $('filterCaption').textContent='Бюджет, площадь, этаж и другие условия'+(used.length?' · '+used.length:'');
 for(const [k,name] of Object.entries(limits)){
  if(f[k+'Min']&&f[k+'Max']&&Number(f[k+'Min'])>Number(f[k+'Max']))notes.push(name+' · минимум выше максимума')
 }
 const c=centerOf(f);
 $('centerInfo').textContent=c?'Центр · '+f.center:f.radiusMax?'Выберите точку на карте для поиска в радиусе':'Можно выбрать любую точку или нажать «Искать рядом» у объекта';
 $('queryInfo').textContent=notes.length?'Условия · '+notes.join('   /   '):''
}

function drawIndices(){
 const values=data.indices?.[category]?.[$('op').value]||{},root=$('indices');
 root.replaceChildren();
 for(const [key,name] of Object.entries({day:'Сутки',week:'Неделя',month:'Месяц',quarter:'Квартал',year:'Год'})){
  const a=values[key],box=el('div');
  box.append(el('span',name),el('b',a?(a.change>0?'+':'')+fmt(a.change,2)+'%':'—'),
   el('small',a?a.date.split('-').reverse().join('.')+' · '+fmt(a.count)+' цен':'Мало истории'));
  if(a)box.title='Медиана на дату сравнения · '+fmt(a.unit,2)+' '+units();
  const p=a?.paired;
  if(p){
   box.append(el('br'),el('strong',p.change==null?'Мало пар':'Те же объекты · '+(p.change>0?'+':'')+fmt(p.change,2)+'%'),
    el('br'),el('small','Пар '+fmt(p.count)+' · охват '+fmt(p.coverage,1)+'% · сейчас '+fmt(p.current)+' цен'));
   if(p.coverage<50||p.count<5)box.append(el('p','Состав выборок различается. Выводы ограничены.','warnText'))
  }else if(a)box.append(el('p','Парный расчёт недоступен.','hint'));
  root.append(box)
 }
}
function groupValue(r,mode){
 if(mode==='zone'||mode==='street')return r[mode]?JSON.stringify([r.region,r.town,normalize(r[mode])]):null;
 if(mode==='building')return r.building??null;
 return r[mode]||'Без названия'
}
function groupCell(cell,r,mode,key){
 if(mode==='building'&&key!=null)cell.append(button(r.address,()=>openBuilding(r),'link'));
 else if(mode==='zone'||mode==='street')cell.textContent=key==null?'Не указано':[r.town,r[mode]].filter(Boolean).join(' · ');
 else cell.textContent=key??'Нет точного адреса'
}
const floorText=r=>r.floor==null?'—':fmt(r.floor)+(r.floors?' из '+fmt(r.floors):'');
const quote=([stamp,v,b,p])=>stamp+' · '+fmt(v,2)+' ₽'+(b==='per_sqm'?'/м²':'')+(p?' · '+val(p):'');
function openBuilding(r){
 const root=modal(r.address),current=data.rows.filter(a=>a.building===r.building);
 const past=data.buildings?.[r.building]||[],active=current.filter(a=>a.active&&!a.tags.includes('transient'));
 const transient=current.filter(a=>a.tags.includes('transient'));
 const info=el('div',null,'section');
 info.append(el('h3','Карточка здания'),el('p','Активных объявлений '+active.length+' · снятых '+(current.length-active.length-transient.length+past.length)+' · временно недоступных '+transient.length),
  el('small','Совпадают регион, населённый пункт, улица и номер дома. У одного помещения может быть несколько объявлений.'));
 const stats=el('div',null,'metrics');
 for(const op of ['sale','rent']){
  const unique=new Map();
  for(const a of active)if(a.op===op&&eligible(a)&&a.unit&&!unique.has(a.grp||a.id))unique.set(a.grp||a.id,rate(a));
  const box=el('div');box.append(el('small',val(op)+' · с ценой '+unique.size),el('b',unique.size?fmt(median([...unique.values()]),2)+' '+units(r.category,op):'—'));stats.append(box)
 }
 info.append(stats);root.append(info);
 for(const a of [...active,...transient,...current.filter(a=>!a.active&&!a.tags.includes('transient')),...past]){
  const box=el('div',null,'section'),name=a.site+' · '+a.ext;
  box.append(a.id==null?el('b',name):button(name,()=>openOffer(a),'link'),
   ' · '+val(a.op)+' · '+a.type+' · '+surface(a)+(a.floor!=null?' · этаж '+floorText(a):''),
   el('p','С '+a.first+' · '+(a.tags?.includes('transient')?'временно недоступно':a.active?'активно':('снято '+(a.removed||a.history?.find(h=>h[1]==='removed')?.[0]||''))),'hint'));
  if(a.unit)box.append(el('b',price(a)));
  if(a.prices?.length){
   const log=el('details');log.append(el('summary','История цен · '+a.prices.length));
   for(const p of a.prices)log.append(el('p',quote(p)));box.append(log)
  }
  root.append(box)
 }
}
const compareOpen=button('Сравнить',showComparison);
compareOpen.id='compareOpen';$('decisions').before(compareOpen);
$('sort').add(new Option('Выше доходность','yield'));
const comparable=new Map(data.rows.map(r=>[uid(r),r]));
prefs.compare=[...new Set(Array.isArray(prefs.compare)?prefs.compare:[])].filter(id=>comparable.has(id)).slice(0,6);
function compareCount(){
 compareOpen.textContent='Сравнить · '+prefs.compare.length;
 compareOpen.classList.toggle('on',prefs.compare.length>1);
 for(const b of document.querySelectorAll('button.track')){
  const has=prefs.compare.includes(b.dataset.uid);
  b.classList.toggle('on',has);b.textContent=has?'✓ В сравнении':'+ Сравнить';b.setAttribute('aria-pressed',String(has))
 }
}
function compareButton(r){
 const b=button('',()=>{
  const id=uid(r);
  if(prefs.compare.includes(id))prefs.compare=prefs.compare.filter(v=>v!==id);
  else if(prefs.compare.length<6)prefs.compare.push(id);
  else {showComparison();return}
  persist();compareCount()
 },'track');
 b.dataset.uid=uid(r);b.textContent=prefs.compare.includes(uid(r))?'✓ В сравнении':'+ Сравнить';
 b.classList.toggle('on',prefs.compare.includes(uid(r)));return b
}
function showComparison(){
 const root=modal('Сравнение объектов'),list=prefs.compare.map(id=>comparable.get(id));
 $('detail').classList.add('comparison');
 root.append(el('p','Добавьте до шести объявлений из списка или карточки. Сравнение сохраняется в этом браузере.','section'));
 if(!list.length)return;
 const wrap=el('div',null,'scroll'),t=el('table',null,'compare'),head=t.createTHead().insertRow();
 head.append(el('th','Параметр'));
 for(const r of list){
  const cell=el('th');
  cell.append(button(r.site+' · '+r.ext,()=>openOffer(r),'link'),el('p'),
   button('Убрать',()=>{prefs.compare=prefs.compare.filter(id=>id!==uid(r));persist();compareCount();showComparison()},'link'));
  head.append(cell)
 }
 const body=t.createTBody();
 const fields=[
  ['Адрес',r=>r.address],['Сделка',r=>val(r.op)+(r.tags.includes('transient')?' · временно недоступно':r.active?r.stale?' · устарело':'':' · снято')],
  ['Тип',r=>r.purpose||r.type],['Площадь',surface],['Цена объекта',r=>amount(r,total(r))],['Ставка',price],
  ['Оценка',r=>r.estimate?amount(r,r.estimate.low)+' – '+amount(r,r.estimate.high):'—'],
  ['Доходность',r=>r.income?fmt(r.income.yield_pct,2)+'%':'—'],['Окупаемость',r=>r.income?fmt(r.income.payback,1)+' г.':'—'],
  ['Этаж',floorText],['Мощность',r=>r.power==null?'—':fmt(r.power)+' кВт'],['Потолки',r=>r.ceiling?fmt(r.ceiling,2)+' м':'—'],
  ['Ремонт',r=>r.insights?.condition],['Отделка',r=>r.insights?.finish],['Преимущества',r=>r.insights?.pros?.join(', ')],
  ['Ограничения',r=>r.insights?.cons?.join(', ')],['Срок размещения',r=>r.days+' дн.'],['Проверка',r=>r.checked]
 ];
 for(const [name,get] of fields){
  const tr=body.insertRow();tr.append(el('th',name));for(const r of list)tr.append(el('td',get(r)||'—'))
 }
 wrap.append(t);root.append(wrap)
}
function specs(r){
 return [r.floor!=null?'Этаж '+floorText(r):r.floors?'Этажей '+r.floors:null,
    r.power!=null?fmt(r.power)+' кВт':null,r.ceiling?'Потолки '+fmt(r.ceiling,2)+' м':null,
    r.entrance!=null?'Отдельный вход · '+val(r.entrance):null,r.zone].filter(Boolean).join(' · ')
}
function offerActions(h,r){
 const n=el('nav',null,'actions'),pdf=button('Печать / PDF',()=>printOffer(r,pdf),'on');
 if(total(r)!=null)h.append(el('p','За объект · '+amount(r,total(r)),'offer-head'));
 if(specs(r))h.append(el('p',specs(r)));
 n.append(compareButton(r),button('К сравнению',showComparison),pdf);
 if(r.building!=null)n.append(button('Карточка здания',()=>openBuilding(r)));
 if(pinned(r))n.append(button('На карте',()=>{$('detail').close();selectPoint(r,true)}));
 h.append(n)
}
function peerTable(root,title,ids,print){
 const wrap=el('div',null,'scroll'),table=el('table'),head=table.createTHead().insertRow(),body=table.createTBody();
 for(const name of ['Аналог','Адрес','Площадь','Ставка'])head.append(el('th',name));
 for(const id of ids){
  const r=raw.get(id);if(!r)continue;
  const tr=body.insertRow(),cell=tr.insertCell(),label=r.site+' · '+r.ext;
  cell.append(print?el('span',label):button(label,()=>openOffer(indexById.get(id)),'link'));
  tr.append(el('td',r.address),el('td',surface(r)),el('td',price(r)))
 }
 wrap.append(table);
 if(print)root.append(el('h3',title),wrap);
 else {const view=el('details');view.append(el('summary',title+' · '+ids.length),wrap);root.append(view)}
}
function metrics(box,items){
 const grid=el('div',null,'metrics');
 for(const [name,value] of items){
  const item=el('div');item.append(el('small',name),el('b',value));grid.append(item)
 }
 box.append(grid)
}
function evidenceSections(part,r,print=false){
 const e=r.estimate,y=r.income,t=r.duration,i=r.insights;
 opportunitySections(part,r,print);
 if(r.active){
  const b=part(r.op==='sale'?'Оценка по предложениям':'Ориентир аренды за месяц');
  if(e){
   metrics(b,[['Нижняя граница',amount(r,e.low)],['Медиана',amount(r,e.mid)],['Верхняя граница',amount(r,e.high)]]);
   b.append(el('p','Средние 50% ставок аналогов пересчитаны на площадь объекта. В выборке тот же район и тип или назначение, площадь от 67 до 150%. Цены взяты из объявлений.','hint'));
   if(e.bargain)b.append(el('p','Запрошено на '+fmt(e.premium,1)+'% выше медианы. Ориентир для торга · снижение на '+fmt(e.bargain[0])+'–'+fmt(e.bargain[1])+' ₽ до верхней границы или медианы.','warnText'));
   peerTable(b,'Аналоги для оценки',e.ids,print)
  }else b.append(el('p',r.reviewed?'Нет оценки для локальной правки. Пересчёт выполняется при обновлении отчёта из базы.':r.stale?'Сначала нужно обновить объявление.':'Недостаточно проверенных сопоставимых предложений для оценки.','hint'));
  if(y){
   const income=part('Потенциал аренды');
   metrics(income,[['За месяц',fmt(y.monthly)+' ₽'],['Валовая доходность',fmt(y.yield_pct,2)+'%'],['Окупаемость',fmt(y.payback,1)+' г.']]);
   income.append(el('p','Расчёт за год · '+fmt(y.annual)+' ₽ аренды при цене покупки '+fmt(total(r))+' ₽. Без учёта простоя, налогов и расходов.','hint'));
   peerTable(income,'Аналоги аренды',y.ids,print)
  }
  if(r.op==='sale'){
   const duration=part('Срок до снятия с продажи');
   duration.append(el('p',t?'Ориентир · ещё '+t.days+' дн. По наблюдениям за сопоставимыми объявлениями, подтверждённых снятий '+t.count+'.':'Пока недостаточно наблюдений для прогноза.'),
    el('small','Учтены и действующие предложения. Снятие объявления не подтверждает продажу.'))
  }
 }
 if(i&&(i.condition||i.finish||i.pros?.length||i.cons?.length||i.conflicts?.length)){
  const box=part('Характеристики и проверка');
  if(i.condition)box.append(el('p','Состояние · '+i.condition));
  if(i.finish)box.append(el('p','Отделка · '+i.finish));
  if(i.pros?.length)box.append(el('p','Преимущества · '+i.pros.join(', ')));
  if(i.cons?.length)box.append(el('p','Ограничения · '+i.cons.join(', ')));
  for(const conflict of i.conflicts||[])box.append(el('p','Проверить · '+conflict,'warnText'))
 }
}

// Версия для печати использует локальные фотографии и те же аналоги, что и оценка.
async function preparePaper(r){
 const root=$('paper');root.replaceChildren();
 const part=title=>{
  const box=el('section',null,'section');box.append(el('h3',title));root.append(box);return box
 };
 root.append(el('b','REMA   /   '+data.stamp+'   /   '+r.site+' · '+r.ext),
   el('h1',r.title||r.type),el('p',r.address),external(r));
 const summary=part(val(r.op)+' · '+(r.purpose||r.type));
 metrics(summary,[['Цена объекта',amount(r,total(r))],['Площадь',surface(r)],['Ставка',price(r)]]);
 summary.append(el('p',specs(r)),el('p',(r.tags.includes('transient')?'Временно недоступно':r.active?'Проверено '+r.checked:'Объявление снято')+' · '+r.days+' дн. в экспозиции'));
 if(r.brief)summary.append(el('p',r.brief));
 if(!r.unit&&r.price)summary.append(el('p','Цена в объявлении · '+quote(['',r.price,r.basis,r.period]).slice(3)));
 if(r.price_issue||r.stale||r.reviewed)summary.append(el('p',[r.price_issue,r.stale?'Устаревшие данные':'',r.reviewed?'Есть локальная проверка':''].filter(Boolean).join(' · '),'warnText'));
 const paths=(r.pictures||[]).filter(p=>/^(ru09|avito|cian)\/\d{2}\/\d+\/photo-\d{2}\.webp$/.test(p));
 const photos=el('div',null,'photos');root.append(photos);
 const loading=paths.slice(0,6).map(path=>new Promise(resolve=>{
  const img=el('img');img.alt='Фотография объекта';photos.append(img);
  const timeout=setTimeout(()=>{img.remove();resolve()},12000);
  img.onload=()=>{clearTimeout(timeout);resolve()};img.onerror=()=>{img.remove();clearTimeout(timeout);resolve()};img.src='../../media/'+path
 }));
 evidenceSections(part,r,true);
 if(r.prices?.length){
  const log=part('История цен');for(const v of r.prices)log.append(el('p',quote(v)))
 }
 await Promise.all(loading);
 if(!photos.children.length)photos.replaceWith(el('small','Фотографии объекта недоступны.'));
 document.body.classList.add('printing')
}
function closePaper(){
 document.body.classList.remove('printing');$('paper').replaceChildren()
}
async function printOffer(r,b){
 b.disabled=true;b.textContent='Подготовка…';
 try{
  await preparePaper(r);
  window.print()
 }finally{b.disabled=false;b.textContent='Печать / PDF'}
}
window.addEventListener('afterprint',closePaper);
