// Сведения об исходной карточке. Данные попадают только в текстовые узлы.
function accuracyCard(r){
 const box=el('div',null,'periodHint');
 const pin={
  missing:'Координат нет',disputed:'Точка требует проверки',
  building:'Подтверждена точка здания',parcel:'Привязка участка по кадастровому номеру',
  cadastre:'Привязка объекта по кадастровому номеру',
  approximate:'Приблизительно до улицы или района',settlement:'Центр населённого пункта',
  manual:'Точка уточнена вручную',unverified:'Точность исходной точки неизвестна'
 };
 const original=typeof raw!=='undefined'&&raw.get(r.id);
 const changed=original&&(original.lat!==r.lat||original.lon!==r.lon);
 const precision=changed?(r.lat==null||r.lon==null?'missing':'manual'):r.geo_precision;
 if(pin[precision]){
  box.append(el('small',pin[precision]+(precision==='building'&&r.category==='Земля'?' · границы участка неизвестны':'')));
 }
 if(r.parcel_warning)box.append(el('p','Привязка участка неоднозначна. Проверьте номер, контур, площадь и адрес.','warnText'));
 if(r.use_dispute)box.append(el('p','Назначение земли расходится в разных источниках. Сверьте ВРИ.','warnText'));
 if(r.lots?.length){
  box.append(el('p','В описании несколько предложений · '+r.lots.length,'warnText'));
  const list=el('ul');
  for(const item of r.lots){
   const suffix=item.period==='month'?' в месяц':item.period==='year'?' в год':r.op==='rent'?' · период не указан':'';
   list.append(el('li',fmt(item.area,2)+' м² · '+fmt(item.price,2)+' ₽'+(item.basis==='per_sqm'?'/м²':'')+suffix))
  }
  box.append(list,el('small','Пары площадей и цен из описания. Проверьте, относятся ли они к отдельным объектам.'))
 }
 if(r.site_conflicts?.length){
  const names={area:'Площадь, м²',floor:'Этаж',floors:'Этажность',power:'Мощность, кВт',ceiling:'Высота, м',
               entrance:'Отдельный вход',purpose:'Назначение',type:'Тип помещения',total:r.op==='rent'?'Аренда, ₽ в месяц':'Полная цена, ₽'};
  const show=x=>typeof x==='number'?fmt(x,2):typeof x==='boolean'?(x?'Да':'Нет'):String(x);
  box.append(el('p','Расхождения между площадками на момент сбора','warnText'));
  for(const v of r.site_conflicts){
   const line=el('p',(names[v.field]||v.field)+' · здесь '+show(v.own)+' · '+show(v.other)+' у ');
   relatedLinks(line,[v.id]);box.append(line)
  }
  box.append(el('small','Условия и время публикации могут различаться. Сверьте источники перед исправлением.'))
 }
 return box.childNodes.length?box:null
}
