// Результат проверки привязан к показанной подсказке и к версии объявления.
Object.assign(labels,{multi_lot:'Несколько объектов',site_conflict:'Расхождения площадок',geo_approx:'Примерная точка'});
const suggestionNames={geo:'Координаты',kind:'Тип или назначение',period:'Период аренды'};
const methodNames={same_house:'Тот же дом',bounds:'Соседние дома',coordinates:'Координаты в тексте',
 cadastre:'Кадастровый номер',parcel_map:'Контур участка',title:'Заголовок',description:'Описание',
 zone:'Территория',neighbors:'Соседние участки',learned:'Проверенные примеры',land_use:'Землепользование',
 history:'История',duplicate:'Другая площадка',peers:'Аналоги',building:'Здание',conditions:'Условия',
 rate:'Ставка',description_rate:'Ставка в описании',conditions_rate:'Ставка в условиях'};
if(!Array.isArray(prefs.feedback))prefs.feedback=[];
function hintsFor(x){
 const list={...x.suggestions};
 if(!list.period&&x.rent_hint?.period)list.period={...x.rent_hint,value:x.rent_hint.period};
 return Object.entries(list).filter(([k,a])=>suggestionNames[k]&&a).map(([field,a])=>{
  const method=a.method||a.source||'other',value=field==='geo'?[a.lat,a.lon]:a.value;
  const id=JSON.stringify([x.id,x.revision||x.stamp,x.decision||0,field,method,value]);
  return {id,group:field+'/'+method,field,value}
 })
}
function outcome(hint){
 return prefs.feedback.find(f=>f?.id===hint.id)?.state
}
function rememberOutcome(hint,state){
 prefs.feedback=prefs.feedback.filter(f=>f?.id!==hint.id);
 if(state)prefs.feedback.push({id:hint.id,group:hint.group,state});
 if(prefs.feedback.length>5000)prefs.feedback=prefs.feedback.slice(-5000)
}
function recordOutcomes(x,values){
 for(const hint of hintsFor(x)){
  const {field,value}=hint;
  const keys=field==='geo'?['lat','lon']:[field==='kind'?'review_kind':'period'];
  if(values&&keys.some(k=>Object.hasOwn(values,k))){
   const same=keys.every((k,i)=>values[k]===(field==='geo'?value[i]:value));
   rememberOutcome(hint,same?'confirmed':'changed')
  }else if(outcome(hint)!=='rejected')rememberOutcome(hint,null)
 }
}
function methodStats(){
 const result=new Map();
 function row(name){
  if(!result.has(name))result.set(name,{confirmed:0,rejected:0,changed:0,shown:0});
  return result.get(name)
 }
 for(const x of raw.values())for(const h of hintsFor(x))row(h.group).shown++;
 for(const f of prefs.feedback)if(f&&typeof f.group==='string'&&['confirmed','changed','rejected'].includes(f.state))row(f.group)[f.state]++;
 return result
}
function confidenceMinimum(){
 const value=prefs.suggestionMinimum;
 return Number.isInteger(value)&&value>=0&&value<=100?value:75
}
function lowAgreement(s){
 const total=s.confirmed+s.changed+s.rejected;
 return total>=10 && 100*s.confirmed < confidenceMinimum()*total
}
function addFeedback(node,r,field){
 const hint=hintsFor(raw.get(r.id)||r).find(h=>h.field===field);
 if(!hint)return;
 const item=el('span',null,'feedback');
 const action=[...node.querySelectorAll('button')].find(b=>b.textContent.startsWith('Подставить'));
 // Сохраняем исходную кнопку для отмены отказа без повторного открытия карточки.
 const target=document.createComment('suggestion');
 if(action)action.after(target);
 const refreshDecision=()=>{
  const current=outcome(hint);
  item.replaceChildren();
  const stats={confirmed:0,rejected:0,changed:0};
  for(const f of prefs.feedback)if(f?.group===hint.group&&Object.hasOwn(stats,f.state))stats[f.state]++;
  const total=stats.confirmed+stats.changed+stats.rejected;
  if(total>=10)item.append(el('small','Подтверждения метода · '+fmt(100*stats.confirmed/total,1)+'% из '+fmt(total)));
  if(lowAgreement(stats)||current==='rejected')action?.remove();
  else if(action)target.before(action);
  if(lowAgreement(stats))item.append(el('small','Мало подтверждений по этому методу. Введите проверенное значение вручную.','warnText'));
  if(current)item.append(el('small',({confirmed:'Подтверждено',changed:'Исправлено вручную',rejected:'Отклонено'})[current]));
  if(!current||current==='rejected'){
   item.append(button(current?'Отменить отказ':'Отклонить подсказку',()=>{
    rememberOutcome(hint,current?null:'rejected');persist();refreshDecision()
   },'link'))
  }
 };
 node.append(item);refreshDecision()
}
function qualityDashboard(){
 const root=modal('Качество данных'),q=data.quality||{},issues=q.coverage||[];
 const header=el('div',null,'section');
 root.append(header);
 header.append(el('h3','Заполненность по площадкам'),
  el('p','Показаны поля ниже минимума в группах от 20 объявлений. Для периода аренды учитываются предложения с известной ценой. Подсказки не засчитываются.','hint'));
 if(!issues.length)header.append(el('p',q.coverage?'Нарушений минимальных порогов нет.':'Для проверки нужен новый снимок.'));
 for(const issue of issues){
  const [site,op,cat]=issue.group.split('/'),line=el('div',null,'qualityLine');
  const label=el('div');label.append(el('b',site+' · '+cat+' · '+val(op)),el('div',issue.label+' · '+fmt(issue.valid)+' из '+fmt(issue.count)));
  const meter=el('div'),bar=el('progress');bar.max=100;bar.value=issue.percent;bar.setAttribute('aria-label',issue.label);
  meter.append(el('b',fmt(issue.percent,1)+'%'),el('small','  минимум '+issue.minimum+'%'),el('br'),bar);
  line.append(label,meter);header.append(line)
 }
 const detail=el('div',null,'section');
 root.append(detail);
 detail.append(el('h3','Результаты проверки подсказок'),el('p','В этом браузере сохраняются последние 5 000 решений. Считаем только проверенные подсказки. Одна подсказка одной версии учитывается один раз.','hint'));
 const select=el('select');select.id='suggestionMinimum';select.setAttribute('aria-label','Минимальная доля подтверждений');
 for(const n of [0,50,60,70,75,80,90,95,100])select.add(new Option(n?n+'%':'Выключен',n));
 select.value=String(confidenceMinimum());
 const panel=el('div');panel.id='methodStats';
 function draw(){
  panel.replaceChildren();
  for(const [key,s] of [...methodStats()].sort(([a],[b])=>a.localeCompare(b))){
   const [field,method]=key.split('/'),line=el('div',null,'qualityLine');
   const total=s.confirmed+s.changed+s.rejected;
   const title=el('div');title.append(el('b',(suggestionNames[field]||field)+' · '+(methodNames[method]||'Другие признаки')),
    el('div','В отчёте '+s.shown+' · подтверждено '+s.confirmed+' · исправлено '+s.changed+' · отклонено '+s.rejected,'hint'));
   const rate=el('div');rate.append(el('b',total?fmt(s.confirmed/total*100,1)+'%':'Нет решений'),
    el('div',total<10?'Мало проверок':lowAgreement(s)?'Ручной ввод':'Подстановка доступна',lowAgreement(s)?'warnText':'hint'));
   line.append(title,rate);panel.append(line)
  }
  if(!panel.childElementCount)panel.append(el('p','Нет подсказок или решений.'))
 }
 select.onchange=()=>{prefs.suggestionMinimum=Number(select.value);persist();draw()};
 detail.append(el('span','Порог подтверждений  '),select,el('p','После 10 проверок одного метода при доле подтверждений ниже порога остаётся ручной ввод. Порог не влияет на сбор и исходные данные.','hint'),panel);
 draw();
 if(q.valuations||q.photos?.segments){
  const box=el('div',null,'section');root.append(box);box.append(el('h3','Повторное использование расчётов'));
  for(const [name,value] of [['Расчёты стоимости',q.valuations],['Группы фотографий',q.photos?.segments]]){
   if(value?.reused!=null)box.append(el('p',name+' · повторно использовано '+fmt(value.reused)+' · пересчитано '+fmt(value.computed)))
  }
  if(q.photos?.pending!=null)box.append(el('p','Фото в очереди отпечатков · '+fmt(q.photos.pending)))
 }
}
const qualityButton=button('Качество данных',qualityDashboard);
qualityButton.id='qualityDashboard';
$('decisions').before(qualityButton);
