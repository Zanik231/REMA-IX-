// Локальный индекс строится по снимку при первом смысловом запросе.
// Первая часть вектора — слова и их контекст в корпусе. Вторая — темы.
// Профили тем дают опору для редких формулировок даже в малой выборке.
const semanticIndex=(()=>{
 const topics=[
  'Офис кабинет офисный деловой центр переговоры переговорная встречи команда сотрудники рабочие места коворкинг клиентами',
  'Магазин торговля торговый розница покупатели витрина бутик продажи посетители трафик поток людное проходное',
  'Пункт выдачи заказы покупатели маркетплейс интернет посылки пвз самовывоз торговля клиентами',
  'Кафе кухня общепит ресторан столовая кофейня пекарня кулинария питание еда готовка вытяжка вытяжной вентиляция',
  'Склад хранение грузы товары отгрузка разгрузка погрузка фуры транспорт логистика стеллажи ангар ворота пандус',
  'Производство производственный цех мастерская станки завод промышленность оборудование сборка фабрика',
  'Автосервис автомойка сервис автомобилей шиномонтаж обслуживание автотехцентр гараж бокс подъемник',
  'Медицина клиника врач пациенты прием стоматология медцентр медицинский кабинет процедурный',
  'Салон красоты парикмахерская маникюр массаж барбершоп услуги студия косметология',
  'Спорт тренировки танцы фитнес йога студия зал спортивный',
  'Готовый бизнес арендатор доход инвестиции окупаемость поток арендаторами габ',
  'Реконструкция реконструкции требует ремонт черновая переделка капитальный обновление восстановление',
  'Чистовая отделка готовое свежее хорошее отличное состояние въехать сразу заехать улучшенная',
  'Ижс строительство коттедж частный дом жилье загородный индивидуальный жилой',
  'Снт днп дача сад садоводство огород дачный отдых',
  'Сельскохозяйственное хозяйство ферма лпх пашня посев выращивание аграрная',
  'Общественный транспорт остановка маршрут доступность пересадка',
  'Автомобили парковка машино-места стоянка подъезд авто транспорт'
 ];
 const stop=new Set(('или также есть под над рядом около ваш помещение нежилое нежилой недвижимость коммерческая '+
  'объект продажа продам сдам аренда аренду купить свободного назначения указано сдаю сдается продается '+
  'для нужно нужен ищу подойдут подходит подойдет хочу как где чем можно меня свой').split(' '));
 function stem(t){
  if(t.length<5)return t;
  const s=t.replace(/(иями|ями|ами|ого|его|ому|ему|ыми|ими|ая|яя|ое|ее|ие|ые|ый|ий|ой|ом|ем|ым|им|ую|юю|ам|ям|ах|ях|ов|ев|ет|ы|и|а|я|е|у|ю|ь)$/,'');
  return s.length>=3?s:t
 }
 function terms(input){
  return new Set(normalize(input).split(/[^а-яa-z0-9]+/).filter(t=>t.length>=3&&!/\d/.test(t)&&!stop.has(t)).map(stem).slice(0,40))
 }
 function content(r){
  const i=r.insights||{},v=r.vision||{};
  // Утверждения и ожидания разделены. Не используем догадки о цене и текст заключения.
  const scene=i.photo_issues?.length?[]:(v.interiors||[]).filter(s=>s.value!=='посторонний сюжет').map(s=>s.value);
  const signs=i.photo_issues?.length?[]:(v.ocr||[]).map(s=>s.text);
  const features=[r.type,r.purpose,i.condition,i.finish,...(i.pros||[]),...scene,...signs];
  if(i.cons?.includes('Требуется ремонт'))features.push('требует ремонт');
  return terms([...features,r.title].filter(Boolean).join(' '))
 }
 function add(vector,term,weight){
  vector.set(term,(vector.get(term)||0)+weight)
 }
 function unit(vector){
  let sum=0;
  for(const w of vector.values())sum+=w*w;
  if(sum>0)for(const [term,w] of vector)vector.set(term,w/Math.sqrt(sum));
  return vector
 }
 function cosine(left,right){
  let dot=0;
  for(const [term,w] of left)dot+=w*(right.get(term)||0);
  return dot
 }
 function build(){
  const df=new Map(),pairs=new Map(),samples=new Set(),places=new Set(),towns=new Set(),tokens=new Map(),profiles=new Map();
  topics.forEach((value,k)=>{
   for(const term of terms(value)){
    if(!profiles.has(term))profiles.set(term,[]);
    profiles.get(term).push(k)
   }
  });
  for(const r of data.rows){
   const words=content(r);tokens.set(r,words);
   for(const w of terms([r.address,r.district,r.town,r.zone].join(' ')))places.add(w);
   for(const w of terms(r.town))towns.add(w);
   const id=r.grp||r.id;
   if(!r.active||samples.has(id))continue;
   samples.add(id);
   for(const word of words){
    add(df,word,1);
    if(!pairs.has(word))pairs.set(word,new Map());
    for(const context of words)if(context!==word)add(pairs.get(word),context,1)
   }
  }
  // Нормированная совместная встречаемость. Учитываем повторившиеся
  // контексты, по одному голосу на группу объявлений.
  const neighbours=new Map(),size=Math.max(samples.size,1);
  for(const [term,context] of pairs){
   const related=[];
   for(const [other,count] of context){
    const freq=df.get(term)*df.get(other);
    if(count<3||count*size<=freq*1.3)continue;
    const association=count/Math.sqrt(freq);
    if(association>=.18)related.push([other,association])
   }
   if(related.length)neighbours.set(term,related.sort((a,b)=>b[1]-a[1]).slice(0,8))
  }
  function vector(words,primary){
   const sparse=new Map(),topics=new Map();
   for(const t of words){
    const weight=(primary?.has(t)?2:1)*(1+Math.min(4,Math.log((1+size)/(1+(df.get(t)||0)))));
    add(sparse,t,weight);
    for(const [other,similarity] of neighbours.get(t)||[])add(sparse,other,weight*.42*similarity)
   }
   for(const [term,weight] of sparse){
    const indexes=profiles.get(term);
    if(indexes)for(const k of indexes)add(topics,k,weight/Math.sqrt(indexes.length))
   }
   return {words:unit(sparse),topics:unit(topics)}
  }
  const docs=new WeakMap();
  for(const [r,words] of tokens)docs.set(r,vector(words,terms([r.type,r.purpose].join(' '))));
  return {docs,vector,place:t=>towns.has(stem(t))||(places.has(stem(t))&&!df.has(stem(t))&&!profiles.has(stem(t)))}
 }
 let model=null;
 const cache=new Map();
 return function(value){
  const key=normalize(value);
  if(cache.has(key))return cache.get(key);
  const query=searchQuery(key);
  if(!query.words.length){
   const exact={score:r=>query.matches(r)?1:0};
   if(cache.size>=20)cache.clear();
   cache.set(key,exact);
   return exact
  }
  model??=build();
  const fixed=query.words.filter(t=>/\d/.test(t)||model.place(t));
  const parts=key.split(/[^а-яa-z0-9]+/).filter(Boolean);
  // Отрицание неизвестного признака нельзя заменить поиском его наличия.
  const absent=query.words.filter(t=>parts.some((w,j)=>w===t&&['без','нет'].includes(parts[j-1])));
  const words=terms(query.words.filter(t=>!fixed.includes(t)&&!absent.includes(t)).join(' '));
  const q=model.vector(words),scores=new WeakMap();
  function score(r){
   if(!query.required(r))return 0;
   if(absent.length){
    const text=normalize([r.title,r.insights?.condition,r.insights?.finish].join(' '));
    if(!absent.every(t=>text.includes('без '+t)||text.includes('нет '+t)))return 0
   }
   if(fixed.length){
    const address=normalize([r.address,r.district,r.town,r.zone].join(' '));
    const hay=normalize([r.ext,address,r.title].join(' '));
    if(!fixed.every(t=>/\d/.test(t)?hay.includes(t):address.includes(stem(t))))return 0
   }
   if(!words.size)return fixed.length||absent.length||query.matches(r)?1:0;
   if(!scores.has(r)){
    const row=model.docs.get(r);
    const lexical=cosine(q.words,row.words);
    const topical=cosine(q.topics,row.topics);
    // Вне тем работают и слова, появившиеся только в накопленных объявлениях.
    const semantic=(lexical>=.20||topical>=.45) ? .65*lexical+.35*topical : 0;
    scores.set(r,semantic)
   }
   return (query.matches(r)?1:0)+scores.get(r)
  }
  if(cache.size>=20)cache.clear();
  const result={score};
  cache.set(key,result);
  return result
 }
})();
function semanticMatch(r,value){
 return semanticIndex(value).score(r)>0
}
function searchSort(list){
 const text=$('search').value.trim();
 if($('matchMode').value!=='semantic'||$('sort').value!=='recent'||!text)return;
 const q=semanticIndex(text),weights=new Map(list.map(r=>[r,q.score(r)]));
 list.sort((a,b)=>weights.get(b)-weights.get(a))
}
function semanticHint(filters){
 const on=filters.matchMode==='semantic'&&filters.search?.trim();
 $('sort').querySelector('[value=recent]').textContent=on?'Ближе по смыслу':'Недавно проверенные';
 if(!on)return;
 const info=$('queryInfo');
 info.textContent+=(info.textContent?'   /   ':'')+'Поиск по смыслу учитывает контекст объявлений. Указанные суммы и признаки остаются обязательными.'
}
