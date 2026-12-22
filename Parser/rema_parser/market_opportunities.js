// Рейтинг сравнивает активные предложения. Параметры расходов относятся к текущему браузеру.
const scenarioFields = {
 capital:['Весь бюджет, ₽',0], repair:['Ремонт, ₽',0], cost:['Расходы в месяц, ₽',0],
 tax:['Налог с аренды, %',0,100],vacant:['Простой, мес. в год',0,12]
};
let dailyOnly=true,scenario={};
for(const [key,[title,min,max]] of Object.entries(scenarioFields)){
 const label=el('label',title),n=el('input');n.id='invest-'+key;n.type='number';n.step='any';
 n.min=min;if(max!=null)n.max=max;n.placeholder=key==='capital'?'Без лимита':'0';
 n.value=prefs.scenario?.[key]??'';
 n.oninput=()=>{updateLeaders();table()};
 n.onchange=()=>{if(scenario){prefs.scenario=Object.fromEntries(Object.keys(scenarioFields).map(k=>[k,$('invest-'+k).value]));persist()}};
 label.append(n);$('scenario').append(label)
}
$('sort').add(new Option('Выше инвестиционный индекс','invest'));
$('todayOnly').onclick=()=>{dailyOnly=true;updateLeaders()};
$('allOffers').onclick=()=>{dailyOnly=false;updateLeaders()};
function cashflow(r){
 if(!scenario||r.op!=='sale'||!eligible(r)||r.tags.includes('check'))return null;
 const sum=total(r);if(!(sum>0))return null;
 const invested=sum+scenario.repair;
 const net=r.income?r.income.monthly*(12-scenario.vacant)*(1-scenario.tax/100)-12*scenario.cost:null;
 const yieldNet=net==null?null:net*100/invested;
 return {net,yieldNet,invested,years:net>0?invested/net:null}
}
function opportunity(r){
 const result=cashflow(r);if(!result||!r.estimate||!r.liquidity)return null;
 const {invested,yieldNet}=result;
 const gap=100*(1-invested/r.estimate.mid);
 const clamp100=x=>Math.min(100,Math.max(0,x));
 const value=r.valuation_conflict?0:clamp100(50+gap*2);
 const components=[['Цена с ремонтом',value,.3],['Ликвидность',r.liquidity.score,.2],['Качество данных',r.score,.2]];
 if(yieldNet!=null)components.push(['Чистая доходность',clamp100(yieldNet*5),.3]);
 const score=Math.round(components.reduce((s,c)=>s+c[1]*c[2],0));
 return {...result,score,components}
}
function reportTime(s){
 const [day,hm]=s.replace(' · ',' ').split(' ');
 return Date.parse(day.split('.').reverse().join('-')+'T'+hm+':00+07:00')
}
const reportStamp=reportTime(data.stamp);
function withinDay(r){
 if(r.tags.some(t=>['new','returned','repost','drop'].includes(t)))return true;
 return r.history.some(([stamp,kind,changes])=>{
  const age=reportStamp-reportTime(stamp);
  if(!(age>=0&&age<86400000))return false;
  if(kind==='new'||kind==='returned')return true;
  const pair=changes.price;
  return kind==='edit'&&pair&&pair[0]>pair[1]&&pair[1]>1&&!['area','basis','period','operation'].some(k=>k in changes)
 })
}
function updateLeaders(){
 const box=$('leaders');box.replaceChildren();
 $('todayOnly').classList.toggle('on',dailyOnly);$('allOffers').classList.toggle('on',!dailyOnly);
 scenario={};const hint=$('scenarioHint');
 for(const k of Object.keys(scenarioFields)){
  const input=$('invest-'+k);
  if(!input.validity.valid){
   scenario=null;$('bestHint').textContent='Проверьте параметры';hint.textContent='Некорректное значение · '+scenarioFields[k][0];return
  }
  scenario[k]=Number(input.value)
 }
 $('invest-capital').placeholder='Без лимита';
 if($('op').value!=='sale'){
  $('bestHint').textContent='Выберите продажу';hint.textContent='Для расчёта нужна цена покупки.';return
 }
 const list=[],seen=new Set();
 for(const r of rows){
  if(dailyOnly&&!withinDay(r))continue;
  const v=opportunity(r);if(!v||scenario.capital>0&&v.invested>scenario.capital)continue;
  list.push({r,...v})
 }
 list.sort((a,b)=>b.score-a.score||(b.yieldNet??-Infinity)-(a.yieldNet??-Infinity)||a.invested-b.invested);
 for(const a of list){
  const key=a.r.grp||a.r.id;if(seen.has(key))continue;seen.add(key);
  if(seen.size>5)continue;
  const b=button('',()=>openOffer(a.r));
  b.append(el('strong',a.score+' / 100'),el('b',a.r.address),el('span',fmt(a.invested)+' ₽'),el('br'),
   el('small',a.yieldNet==null?'Без расчёта аренды':'Чистая доходность '+fmt(a.yieldNet,2)+'%'));
  box.append(b)
 }
 const period=dailyOnly?'За 24 часа до снимка':'В выборке';
 $('bestHint').textContent=period+' · '+fmt(seen.size)+' с оценкой';
 if(!seen.size)box.append(el('p',dailyOnly?'Нет подходящих событий за сегодня. Выберите «Все предложения» или измените фильтры.':'Нет подходящих объектов с достаточными данными.'));
 hint.textContent='До пяти вариантов из текущей выборки с учётом ремонта. '+(dailyOnly?'Новые, вернувшиеся, перепубликации и снижения цены. ':'')+
 'Пустые поля расходов принимаются за ноль. Без оценки аренды максимум 70 баллов.'
}
$('scoreMethod').onclick=()=>{
 const root=modal('Инвестиционный индекс'),box=el('div',null,'section');
 box.append(el('p','Это настраиваемый способ сравнить варианты по предложениям. Будущая сделка и доход не гарантированы.'),
  el('p','30% · Цена покупки с ремонтом относительно медианной оценки. Цена на уровне медианы даёт 50 баллов, каждые 5% экономии добавляют 10 баллов.'),
  el('p','Когда оценки расходятся по направлению и хотя бы одно отклонение достигает 20%, баллы за цену исключены до проверки. Это уменьшает максимум на 30 баллов.'),
  el('p','20% · Относительная ликвидность. В ней 70% дают позиции по ставке и 30% по сроку размещения. Дешевле и новее — выше. Равные значения получают половину веса.'),
  el('p','20% · Оценка качества данных в карточке.'),
  el('p','30% · Чистая доходность. Каждый процент годовых даёт пять баллов компонента. Без подтверждающих аналогов аренды этот компонент не даёт баллов.'),
  el('p','Компоненты ограничены диапазоном от 0 до 100. Бюджет подбора включает ремонт. Ежемесячные расходы вычитаются за все 12 месяцев, налог задаётся долей полученной аренды. Условия кредита и расходы на перепродажу не учтены.'),
  el('small','Методика относительная. Сравнивайте объекты с одинаковым набором показателей.'));
 root.append(box)
};
$('forecasts').onclick=()=>{
 const root=modal('Проверка прогнозов'),box=el('div',null,'section'),f=data.forecasts||{};
 box.append(el('p','Ранее сохранённая оценка сравнивается с запрошенной ценой той же карточки через 30–33 дня. Учитываются свежие предложения с теми же площадью, типом и видом сделки. Спорные цены исключены.'),
 el('p','Ожидают сверки · цен '+fmt(f.pending)+' · сроков '+fmt(f.durations)));
 for(const op of ['sale','rent']){
  const v=f[op];box.append(el('h3',val(op)),el('p',v?'Наблюдений '+fmt(v.count)+' · медианная абсолютная ошибка '+fmt(v.error,2)+'% · внутри диапазона '+fmt(v.coverage,1)+'%':'Завершённых сравнений пока нет.'))
 }
 if(f.drops){
  const d=f.drops;
  box.append(el('h3','Вероятность снижения цены за 7, 14 и 30 дней'),
   el('p','Наблюдаем '+fmt(d.waiting)+' · завершили 30 дней '+fmt(d.completed)+' · прогнозов в карточках '+fmt(d.covered)),
   el('p','Для прогноза нужно '+fmt(d.minimum)+' независимых аналогов со сходной площадью и историей. Учитываются город, тип объекта, вид сделки, срок показа и снижение относительно начальной цены.'),
   el('small','Учитывается первое наблюдаемое снижение относительно цены на старте окна. Пропуски свыше 36 часов исключают наблюдение. После подтверждённого снятия дальнейшие цены не учитываются.'))
 }
 const t=f.duration;
 box.append(el('h3','Дней до снятия'),el('p',t?'Подтверждённых снятий '+fmt(t.count)+' · медианная абсолютная ошибка '+fmt(t.error,1)+' дн.':'Недостаточно завершённых наблюдений.'),
  el('small','Результаты за последние 365 дней. Цены сделок неизвестны. Для сроков в расчёт входят только наблюдавшиеся снятия, поэтому долгие сроки могут быть недопредставлены.'));
 root.append(box)
};
function opportunitySections(part,r,print){
 const o=opportunity(r)||(r.income&&cashflow(r)),l=r.liquidity,p=r.price_path;
 if(r.drop_chance){
  const d=r.drop_chance,b=part('Вероятность снижения цены');
  metrics(b,[7,14,30].map((days,i)=>[days+' дн. · '+fmt(d.hits[i])+' из '+fmt(d.count),fmt(d.percent[i],1)+'%']));
  b.append(el('small','Доля похожих объектов со снижением цены предложения в указанный срок. Основа расчёта — завершённые 30-дневные наблюдения за последний год. Реальная цена сделки неизвестна.'))
 }
 if(r.valuation_conflict){
  const c=r.valuation_conflict,b=part('Оценки расходятся');
  metrics(b,[['Запрошено',amount(r,c.asking)],['По всем аналогам · '+r.peers,amount(r,c.broad)],['Ближайшие · '+r.estimate.ids.length,amount(r,c.near)]]);
  b.append(el('p','Цена находится между двумя медианами. Как минимум одно отклонение достигает 20%. Проверьте состав аналогов.'+(o?.components?' Баллы за цену в индексе не начислены.':''),'warnText'))
 }
 if(o||l){
  const b=part(o?.score!=null?'Инвестиционный индекс · '+o.score+' / 100':o?'Доход с учётом расходов':'Сравнение с конкурентами');
  if(l)b.append(el('p','Ликвидность '+l.score+' / 100 · аналогов '+l.count+' · медианный срок размещения '+fmt(l.days,1)+' дн.'),
    el('small','Это относительная оценка по ценам и срокам активных предложений. Она не показывает вероятность сделки.'));
  if(o){
   if(o.components)b.append(el('small',o.components.map(([label,score,w])=>label+' '+fmt(score*w,1)+' из '+fmt(100*w)).join(' · ')));
   metrics(b,[['Вложения',fmt(o.invested)+' ₽'],['Годовой доход',o.net==null?'—':fmt(o.net)+' ₽'],['Чистая доходность',o.yieldNet==null?'—':fmt(o.yieldNet,2)+'%'],
     ['Окупаемость',o.years==null?(o.net==null?'—':'Нет окупаемости'):fmt(o.years,1)+' г.']]);
   b.append(el('p','Ремонт '+fmt(scenario.repair)+' ₽ · расходы '+fmt(scenario.cost)+' ₽ в месяц · налог '+fmt(scenario.tax,2)+'% · простой '+fmt(scenario.vacant,2)+' мес.','hint'));
   if(o.net==null)b.append(el('p','Недостаточно аналогов аренды. Индекс рассчитан без доходности.','hint'));
   if(!print)b.append(button('Изменить параметры',()=>{$('detail').close();$('opportunities').open=true;$('opportunities').scrollIntoView({block:'center'})},'link'))
  }
 }
 if(p){
  const box=part('Цена с начала наблюдения');
  box.append(el('p',p.since+' · № '+p.ext+' · '+amount(r,p.start)+' → '+amount(r,p.last)),
   el('p',p.percent===0?'Цена вернулась к начальной':(p.percent>0?'Снижение на ':'Рост на ')+fmt(Math.abs(p.percent),2)+'%'));
  if(p.rebound){
   const b=p.rebound;
   box.append(el('p','После повышения с '+fmt(b.before)+' до '+fmt(b.peak)+' ₽ цена снизилась через '+b.days+' дн. '+(b.net>0?'Снижение от уровня до повышения · '+fmt(b.net,2)+'%.':'Цена осталась на прежнем уровне или выше.')+' Причина изменения неизвестна.','warnText'))
  }
 }
}

function relatedLinks(root,ids){
 for(const id of ids||[]){
  const peer=indexById.get(id);
  if(peer)root.append(' ',button(peer.site+' · '+peer.ext,()=>openOffer(peer),'link'))
 }
}
function reviewEvidence(part,r){
 const v=r.vision;
 if(v?.ocr?.length||v?.interiors?.length){
  const b=part('Сведения с фотографий');
  for(const a of v.ocr||[])b.append(el('p','Текст с фото № '+a.photo+' · '+a.text+' ('+a.confidence+'%)'));
  for(const a of v.interiors||[])b.append(el('p','Возможное назначение · '+a.value+' · фото № '+a.photo+' ('+a.confidence+'%)'));
  b.append(el('small','Проверьте вывод модели по исходному снимку.'))
 }
 if(r.passport){
  const b=part('Единый паспорт · '+r.passport.ids.length+' объявлений');
  b.append(el('small','Оранжевым выделены несовпадающие значения. Рядом с каждым значением указаны источники.'));
  for(const f of r.passport.fields){
   const line=el('p',(keys[f.key]||f.key)+' · '+val(f.value)+' ',f.conflict?'warnText':'');
   relatedLinks(line,f.ids);b.append(line)
  }
 }
 if(r.review_kind)part('Метка для обучения').append(el('p',r.review_kind+(r.reviewed?' · локальная проверка':' · из базы')));
 const s=r.suggestions;
 if(!s)return;
 const b=part('Подсказки для проверки');
 b.append(el('small','Значения не нанесены на карту и не участвуют в расчётах. Подстановка в форму требует отдельного сохранения.'));
 for(const key of ['geo','kind','period']){
  const a=s[key];if(!a)continue;
  const item=el('p'),label=({geo:'Координаты',kind:'Тип или назначение',period:'Период аренды'})[key];
  item.append(el('b',label+' · '+(key==='geo'?[a.lat,a.lon].join(', '):val(a.value))),el('p',a.reason));
  relatedLinks(item,a.ids);
  item.append(el('br'),button('Подставить для проверки',()=>{
   const inputs=key==='geo'?{lat:a.lat,lon:a.lon}:key==='kind'?{review_kind:a.value}:{period:a.value};
   for(const [k,value] of Object.entries(inputs)){
    const field=$('fix-'+k);if(!field)continue;field.value=value;field.focus();field.scrollIntoView({block:'center'})
   }
   $('reviewStatus').textContent='Сверьте значение перед сохранением.'
  },'link'));addFeedback(item,r,key);b.append(item)
 }
}

if(!prefs.journal||typeof prefs.journal!=='object')prefs.journal={};
if(!Array.isArray(prefs.visits))prefs.visits=[];
function recordView(r){
 const id=uid(r),last=prefs.visits[0];
 if(last?.id===id&&Date.now()-last.time<60000)return;
 prefs.visits.unshift({id,time:Date.now(),label:r.address||r.title});prefs.visits.length=Math.min(250,prefs.visits.length);
 persist()
}
function journalBadge(cell,r){
 const note=prefs.journal[uid(r)];
 if(note?.status)cell.append(el('div',note.status,'pill'))
}
function journalSection(part,r){
 const box=part('Личные заметки и переговоры'),n=prefs.journal[uid(r)]||{},stage=el('select'),memo=el('textarea');
 box.classList.add('journal');
 stage.id='negotiations';stage.setAttribute('aria-label','Статус переговоров');stage.add(new Option('Без статуса',''));
 for(const value of ['Интересно','Связаться','Переговоры','Назначен просмотр','Сделано предложение','Сделка закрыта','Отказ'])stage.add(new Option(value,value));
 stage.value=n.status||'';memo.value=n.text||'';memo.maxLength=4000;memo.id='memo';memo.placeholder='Условия, вопросы и следующий шаг';
 const message=el('small','Только в этом браузере. В PDF, Excel и Telegram записи не включаются.');
 box.append(stage,memo,button('Сохранить заметку',()=>{
  const text=memo.value.trim(),status=stage.value;
  if(text||status)prefs.journal[uid(r)]={text,status,time:Date.now(),label:r.address||r.title};
  else delete prefs.journal[uid(r)];
  persist();applyPersonal(r);refresh();message.textContent=text||status?'Заметка обновлена в браузере.':'Заметка удалена.'
 },'on'),message)
}
const diary=button('Мой журнал',()=>{
 const root=modal('Мой журнал');
 for(const [name,items] of [['Заметки и переговоры',Object.entries(prefs.journal).map(([id,n])=>({...n,id})).sort((a,b)=>b.time-a.time)],['Последние просмотры',prefs.visits]]){
  const box=el('div',null,'section');
  box.append(el('h3',name+' · '+items.length));
  for(const item of items){
   const r=comparable.get(item.id),line=el('p'),name=item.label||item.id;
   line.append(r?button(name,()=>openOffer(r),'link'):el('b',name+' · вне снимка'),el('br'),el('small',[new Date(item.time).toLocaleString('ru-RU'),item.id,item.status].filter(Boolean).join(' · ')));
   if(item.text)line.append(el('p',item.text));box.append(line)
  }
  root.append(box)
 }
 if(prefs.visits.length)root.append(button('Очистить историю просмотров',()=>{
  if(confirm('Удалить историю просмотров в этом браузере? Заметки сохранятся.')){prefs.visits=[];persist();diary.click()}
 },'pad'))
});
diary.id='diary';$('inbox').before(diary);
