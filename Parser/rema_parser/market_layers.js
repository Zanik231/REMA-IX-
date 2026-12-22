// Координаты GeoJSON и полигонов хранятся в порядке долгота, широта.
let drawing=false,vertices=[],shapeCache=new Map(),layers=[],baseSource='',lastOnline=0;
const mapNotice=(s)=>{$('mapMessage').textContent=s};
const coordOK=p=>Array.isArray(p)&&pinned({lon:p[0],lat:p[1]});
function polygonPoints(text){
 if(!text)return [];
 if(shapeCache.has(text))return shapeCache.get(text);
 let p;try{p=JSON.parse(text)}catch{return []}
 if(!Array.isArray(p)||p.length<3||p.length>200||!p.every(coordOK))return [];
 if(shapeCache.size>64)shapeCache.clear();shapeCache.set(text,p);return p
}
function inPolygon(r,text){
 if(!text)return true;
 if(!pinned(r)||r.geo_issue)return false;
 const a=polygonPoints(text),x=r.lon,y=r.lat;
 let inside=false;
 for(let i=0,j=a.length-1;i<a.length;j=i++){
  const [x1,y1]=a[i],[x2,y2]=a[j];
  if(Math.abs((x-x1)*(y2-y1)-(y-y1)*(x2-x1))<1e-12&&x>=Math.min(x1,x2)&&x<=Math.max(x1,x2)&&y>=Math.min(y1,y2)&&y<=Math.max(y1,y2))return true;
  if((y1>y)!==(y2>y)&&x<(x2-x1)*(y-y1)/(y2-y1)+x1)inside=!inside
 }
 return inside
}
function toLat(y){return 180/Math.PI*Math.atan(Math.sinh(y*Math.PI/180))}
function mapXY(x,y){
 return [cx+(x-canvas.clientWidth/2)/scale,toLat(cy-(y-canvas.clientHeight/2)/scale)]
}
function updatePolygon(){
 $('finishPoly').hidden=$('backPoly').hidden=!drawing;
 $('finishPoly').disabled=vertices.length<3;$('backPoly').disabled=!vertices.length;
 $('clearPoly').hidden=!$('polygonValue').value&&!drawing;
 $('polygon').textContent=drawing?'Отмена':$('polygonValue').value?'Изменить область':'Выделить область';
 $('polygon').classList.toggle('on',drawing)
}
function stopPolygon(){
 drawing=false;vertices=[];$('map').style.cursor='';mapNotice('');updatePolygon()
}
function addVertex(x,y){
 const p=mapXY(x,y);
 if(vertices.length>=200||!coordOK(p))return;
 vertices.push(p);updatePolygon();draw()
}
$('polygon').onclick=()=>{
 if(drawing){stopPolygon();draw();return}
 stopPicking();drawing=true;vertices=[];$('map').style.cursor='crosshair';
 mapNotice('Выберите вершины щелчками по карте. Нажмите «Замкнуть», когда граница будет готова.');
 updatePolygon();draw()
};
$('pickCenter').addEventListener('click',()=>{if(drawing){stopPolygon();if(picking)$('map').style.cursor='crosshair'}});
$('backPoly').onclick=()=>{vertices.pop();updatePolygon();draw()};
$('finishPoly').onclick=()=>{
 const area=vertices.reduce((sum,[x,y],i)=>{const [u,v]=vertices[(i+1)%vertices.length];return sum+x*v-y*u},0);
 if(vertices.length<3||Math.abs(area)<1e-12){mapNotice('Выберите минимум три точки, образующие область.');return}
 $('polygonValue').value=JSON.stringify(vertices);stopPolygon();refresh()
};
$('clearPoly').onclick=()=>{$('polygonValue').value='';stopPolygon();refresh()};
const poiNames={bus_stop:'Остановка',tram_stop:'Трамвай',station:'Станция',school:'Школа',kindergarten:'Детский сад',hospital:'Больница',clinic:'Поликлиника',doctors:'Медицинский центр',parking:'Парковка',bank:'Банк',atm:'Банкомат',fuel:'АЗС',pharmacy:'Аптека',cafe:'Кафе',restaurant:'Ресторан',supermarket:'Супермаркет',convenience:'Магазин',marketplace:'Рынок',post_office:'Почта',park:'Парк'};
function convertFeatures(input){
 const list=[];
 function append(points,t,polygon=false){
  if(!Array.isArray(points)||!points.length||!points.every(coordOK)||list.length>=12000)return;
  const name=String(t.name||t.title||'').slice(0,90);
  const road=t.highway||t.road;
  const fill=t.building?'#d7d2cb':t.natural==='water'||t.water?'#b8ddea':t.leisure==='park'||t.landuse==='grass'?'#cae6c6':'#e5e9e6';
  if(points.length>=2)list.push({points,name,road,polygon,fill});
  const kind=t.amenity||t.shop||t.railway||(road==='bus_stop'?road:'')||t.leisure||t.category;
  if((kind||points.length===1)&&list.length<12000){
   const [lon,lat]=points.reduce(([x,y],[a,b])=>[x+a/points.length,y+b/points.length],[0,0]);
   const label=poiNames[kind]||(t.shop?'Магазин':kind?String(kind).slice(0,40):'Объект');
   list.push({lon,lat,label,name,poi:true})
  }
 }
 if(input?.type==='FeatureCollection'&&Array.isArray(input.features)){
  for(const f of input.features.slice(0,12000)){
   const t=f?.properties||{},g=f?.geometry,c=g?.coordinates;
   if(!Array.isArray(c))continue;
   if(g.type==='Point')append([c],t);
   if(g.type==='LineString')append(c,t);
   if(g.type==='Polygon')append(c[0],t,true);
   if(g.type==='MultiLineString')for(const line of c)append(line,t);
   if(g.type==='MultiPolygon')for(const p of c)append(p[0],t,true)
  }
 }else if(Array.isArray(input?.elements)){
  for(const e of input.elements.slice(0,12000)){
   const t=e.tags||{};
   if(e.type==='node')append([[e.lon,e.lat]],t);
   else if(e.geometry)append(e.geometry.filter(Boolean).map(p=>[p.lon,p.lat]),t,!!(t.building||t.leisure||t.natural||t.landuse));
   else if(e.center)append([[e.center.lon,e.center.lat]],t)
  }
 }
 return list.sort((a,b)=>(a.poi?3:a.polygon?0:1)-(b.poi?3:b.polygon?0:1))
}
function installLayer(value,source){
 const features=convertFeatures(value);
 if(!features.length){mapNotice('В этом наборе нет доступных точек, улиц или контуров.');return}
 layers=features;baseSource=source;$('clearLayer').hidden=false;
 $('mapCopy').hidden=source!=='OpenStreetMap';
 mapNotice(source+' · объектов инфраструктуры '+layers.filter(a=>a.poi).length+'. Выберите объявление на карте, чтобы увидеть расстояния.');
 if(selected)nearby(selected);draw()
}
$('loadLayer').onclick=()=>$('fileMap').click();
$('fileMap').onchange=async e=>{
 const file=e.target.files[0];e.target.value='';if(!file)return;
 if(file.size>16*1024**2){mapNotice('Выберите GeoJSON для района до 16 МБ.');return}
 try{installLayer(JSON.parse(await file.text()),'Локальный GeoJSON')}catch{mapNotice('Не удалось прочитать GeoJSON.')}
};
$('clearLayer').onclick=()=>{layers=[];baseSource='';$('clearLayer').hidden=$('mapCopy').hidden=true;mapNotice('');$('around').replaceChildren();draw()};
$('streets').onclick=async()=>{
 const b=$('streets'),[w,n]=mapXY(0,0),[e,s]=mapXY(canvas.clientWidth,canvas.clientHeight);
 if(!coordOK([w,n])||!coordOK([e,s])||km({lat:s,lon:w},{lat:n,lon:e})>4){
  mapNotice('Приблизьте карту до района не шире 4 км или нажмите на адрес в таблице, затем снова выберите «Улицы и инфраструктура».');return
 }
 if(Date.now()-lastOnline<15000){mapNotice('Перед повтором подождите 15 секунд.');return}
 if(!confirm('Загрузить улицы и объекты из OpenStreetMap? Сервер Overpass получит границы видимой части карты. Для работы без сети можно открыть локальный GeoJSON.'))return;
 const bounds=[s,w,n,e].map(x=>x.toFixed(5)).join(',');
 const query='[out:json][timeout:16][bbox:'+bounds+'];(way[highway];way[building];way[natural=water];way[leisure=park];node[highway=bus_stop];node[railway];node[shop];node[amenity];way[amenity];way[shop];);out geom 10000;';
 const controller=new AbortController(),timeout=setTimeout(()=>controller.abort(),21000);
 b.disabled=true;lastOnline=Date.now();mapNotice('Загрузка выбранного района…');
 try{
  const resp=await fetch('https://overpass-api.de/api/interpreter',{method:'POST',body:new URLSearchParams({data:query}),signal:controller.signal,credentials:'omit',referrerPolicy:'no-referrer'});
  if(!resp.ok)throw Error('map');
  const obj=await resp.json();if(obj.remark)throw Error('map');installLayer(obj,'OpenStreetMap')
 }catch{mapNotice('Сервис карты недоступен. Повторите позже или выберите локальный GeoJSON.')}finally{clearTimeout(timeout);b.disabled=false}
};
function nearby(r){
 const root=$('around');root.replaceChildren();
 if(!layers.length||!pinned(r))return;
 const found=layers.filter(a=>a.poi).map(a=>[a,km(r,a)]).filter(a=>a[1]<=1.5).sort((a,b)=>a[1]-b[1]);
 root.append(el('b','В радиусе 1,5 км · '+found.length+' по загруженному слою'));
 for(const [a,d] of found.slice(0,15))root.append(el('div',fmt(d*1000)+' м · '+a.label+(a.name?' · '+a.name:'')));
 root.append(el('small','Расстояние по прямой. За пределами загруженного района данные могут быть неполными.'))
}
function drawLayers(g,X,Y,w,h){
 g.save();g.lineJoin=g.lineCap='round';
 if(layers.length){
  const labels=[],names=new Set();
  for(const f of layers){
   if(f.poi){
    const x=X(f.lon),y=Y(f.lat);if(x<0||y<0||x>w||y>h)continue;
    g.beginPath();g.arc(x,y,3.8,0,Math.PI*2);g.fillStyle='#be6d24';g.fill();g.strokeStyle='white';g.lineWidth=1;g.stroke();
    if(scale>=38000)labels.push([f.name||f.label,x,y+11]);continue
   }
   g.beginPath();
   for(const [x,y] of f.points)g.lineTo(X(x),Y(y));
   if(f.polygon){g.closePath();g.fillStyle=f.fill;g.fill();g.strokeStyle='#c9c7c3';g.lineWidth=.75;g.stroke();continue}
   const major=['primary','secondary','trunk','motorway','tertiary'].includes(f.road);
   g.lineWidth=major?7:3;g.strokeStyle='#d5dad6';g.stroke();g.lineWidth-=1;g.strokeStyle=major?'#ffdf9a':'white';g.stroke();
   if(f.name&&!names.has(f.name)){
    const [lon,lat]=f.points[Math.floor(f.points.length/2)],x=X(lon),y=Y(lat);
    if(x>15&&x<w-15&&y>10&&y<h-10){labels.push([f.name,x,y]);names.add(f.name)}
   }
  }
  g.font='11px Segoe UI';g.lineWidth=3;g.strokeStyle='white';g.fillStyle='#42565d';
  const placed=[];
  for(const [name,x,y] of labels){
   if(placed.some(([a,b])=>Math.abs(a-x)<100&&Math.abs(b-y)<18))continue;
   g.strokeText(name,x,y,135);g.fillText(name,x,y,135);placed.push([x,y])
  }
 }
 const poly=drawing?vertices:polygonPoints($('polygonValue').value);
 if(poly.length){
  g.beginPath();for(const [x,y] of poly)g.lineTo(X(x),Y(y));
  if(!drawing)g.closePath();g.fillStyle='#07887a20';g.strokeStyle='#027768';g.lineWidth=2;g.fill('evenodd');g.stroke();
  if(drawing)for(const [x,y] of poly){g.fillStyle='#017468';g.beginPath();g.arc(X(x),Y(y),4,0,2*Math.PI);g.fill()}
 }
 g.restore()
}
