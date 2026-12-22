// Изображения для Excel читаются только из выбранной медиатеки или из папки того же сайта.
const workbookButton=button('Excel',workbookDialog);
workbookButton.id='xlsx';$('sort').before(workbookButton);
function workbookDialog(){
 const root=modal('Выгрузка в Excel'),box=el('div',null,'section'),list=sortedRows();
 root.append(box);box.append(el('h3','По фильтру · '+fmt(list.length)+' объявлений'));
 if(!list.length){box.append(el('p','Выберите непустую выборку.'));return}
 const progress=el('p',null,'hint'),actions=el('nav',null,'actions');
 box.append(el('p','Выгружаются все результаты с числовыми ценами и ссылками. Для фотографий выберите папку media. В таблицу попадёт по одной миниатюре на объявление. Личные заметки остаются в браузере.'),actions,progress);
 const fallback=el('input');fallback.type='file';fallback.webkitdirectory=true;fallback.multiple=true;fallback.hidden=true;box.append(fallback);
 let running=false;
 async function save(images){
  if(running)return;running=true;actions.hidden=true;
  const cancelled=()=>!$('detail').open||!root.contains(box);
  try{
   const result=await buildWorkbook(list,images,(i,n)=>{progress.textContent='Подготовлено '+i+' из '+n},cancelled);
   if(cancelled())return;
   const a=el('a');a.download='REMA-'+data.date+'.xlsx';a.href=URL.createObjectURL(result.file);
   box.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(a.href),60000);
   progress.textContent='Выгружено '+list.length+' строк · фотографий '+result.photos+(images&&result.photos<list.length?' · часть фотографий отсутствует или недоступна.':'')
  }catch{progress.textContent='Не удалось создать файл. Уменьшите выборку и повторите попытку.'}
  finally{running=false;actions.hidden=false}
 }
 fallback.onchange=()=>{
  const selected=new Map([...fallback.files].filter(f=>f.name.endsWith('.webp')).map(f=>[f.webkitRelativePath.split('/').slice(1).join('/'),f]));
  if(!selected.size){progress.textContent='Выберите папку media с фотографиями WebP.';return}
  save(async path=>selected.get(path))
 };
 actions.append(button('С фотографиями',async()=>{
  if(/^https?:$/.test(location.protocol)){
   await save(async p=>{
    const result=await fetch('../../media/'+p,{mode:'same-origin',redirect:'error',signal:AbortSignal.timeout(6000)});
    return result.ok?result.blob():null
   });return
  }
  if(!window.showDirectoryPicker){fallback.click();return}
  try{
   const dir=await window.showDirectoryPicker({mode:'read'});if(dir.name.toLowerCase()!=='media'){progress.textContent='Выберите корневую папку media.';return}
   await save(async p=>{
    const parts=p.split('/'),file=parts.pop();let folder=dir;
    for(const dirName of parts)folder=await folder.getDirectoryHandle(dirName);
    return (await folder.getFileHandle(file)).getFile()
   })
  }catch(e){if(e.name!=='AbortError')fallback.click()}
 },'on'),button('Без фотографий',()=>save(null)))
}
async function smallJpeg(row,images){
 const path=row.pictures?.find(s=>/^(ru09|avito|cian)\/\d{2}\/\d+\/photo-\d{2}\.webp$/.test(s));
 if(!path||!images)return null;
 let bitmap;
 try{
  const file=await images(path);if(!file||file.size>20000000)return null;
  bitmap=await createImageBitmap(file);
  const c=el('canvas'),g=c.getContext('2d');c.width=180;c.height=120;
  const z=Math.min(c.width/bitmap.width,c.height/bitmap.height),w=bitmap.width*z,h=bitmap.height*z;
  g.fillStyle='white';g.fillRect(0,0,c.width,c.height);g.drawImage(bitmap,(180-w)/2,(120-h)/2,w,h);
  const jpeg=await new Promise(done=>c.toBlob(done,'image/jpeg',.78));
  return new Uint8Array(await jpeg.arrayBuffer())
 }catch{return null}finally{bitmap?.close()}
}
async function buildWorkbook(list,images,progress=()=>{},cancelled=()=>false){
 const zip=new JSZip(),ns='http://schemas.openxmlformats.org/',sheet=ns+'spreadsheetml/2006/main',rel=ns+'officeDocument/2006/relationships';
 const xml='<?xml version="1.0" encoding="UTF-8" standalone="yes"?>';
 const clean=v=>String(v??'').replace(/[\x00-\x08\x0B\x0C\x0E-\x1F\uFFFE\uFFFF]/g,'').slice(0,32767).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
 const put=(p,v)=>zip.file(p,xml+v);
 const relationship=(id,type,target,external=false)=>'<Relationship Id="'+id+'" Type="'+rel+'/'+type+'" Target="'+clean(target)+'"'+(external?' TargetMode="External"':'')+'/>';
 const rels=(path,items)=>put(path,'<Relationships xmlns="'+ns+'package/2006/relationships">'+items.join('')+'</Relationships>');
 const formats=['workbook','worksheet','styles','drawing'],types=['sheet.main','worksheet','styles','drawing'];
 const columns=['Фото','Объявление','Адрес','Сделка','Тип / назначение','Площадь, м²','Стоимость, ₽¹','Оценка, ₽¹','Доходность, %','Чистая, %','Индекс','Этаж','Мощность, кВт','Проверено','Источник'];
 const widths=[19,23,39,14,24,16,19,19,16,13,12,10,16,21,19];
 const cells=(a,n)=>a.map((v,i)=>{
  const ref=String.fromCharCode(i+65)+n,s=n===1?1:i===14&&v?3:2;
  const cell='<c r="'+ref+'" s="'+s+'"';
  if(v==null)return cell+'/>';
  if(Number.isFinite(v))return cell+'><v>'+v+'</v></c>';
  return cell+' t="inlineStr"><is><t xml:space="preserve">'+clean(v)+'</t></is></c>'
 }).join('');
 const rowsXML=['<row r="1" ht="32" customHeight="1">'+cells(columns,1)+'</row>'],draw=[],imageRels=[],links=[],sheetRels=[];
 for(let i=0;i<list.length;i++){
  if(cancelled())throw Error('cancelled');
  const r=list[i],line=i+2,peer=external(r),url=peer.tagName==='A'?peer.href:null,score=opportunity(r)||cashflow(r);
  const jpg=await smallJpeg(r,images);
  if(jpg){
   const id=draw.length+1,part='image'+id+'.jpg';
   zip.file('xl/media/'+part,jpg);
   imageRels.push(relationship('pic'+id,'image','../media/'+part));
   draw.push('<xdr:oneCellAnchor><xdr:from><xdr:col>0</xdr:col><xdr:colOff>28575</xdr:colOff><xdr:row>'+(line-1)+'</xdr:row><xdr:rowOff>19050</xdr:rowOff></xdr:from><xdr:ext cx="1143000" cy="762000"/><xdr:pic><xdr:nvPicPr><xdr:cNvPr id="'+id+'" name="Фото '+id+'"/><xdr:cNvPicPr/></xdr:nvPicPr><xdr:blipFill><a:blip r:embed="pic'+id+'"/><a:stretch><a:fillRect/></a:stretch></xdr:blipFill><xdr:spPr><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></xdr:spPr></xdr:pic><xdr:clientData/></xdr:oneCellAnchor>')
  }
  if(url){
   sheetRels.push(relationship('link'+line,'hyperlink',url,true));
   links.push('<hyperlink ref="O'+line+'" r:id="link'+line+'"/>')
  }
  const numbers=[null,r.site+' · '+r.ext,r.address,val(r.op),r.purpose||r.type,r.area,total(r),r.estimate?.mid,r.income?.yield_pct,
   score?.yieldNet==null?null:Math.round(score.yieldNet*100)/100,score?.score,r.floor,r.power,r.checked,url?'Открыть':null];
  rowsXML.push('<row r="'+line+'" ht="'+(jpg?65:35)+'" customHeight="1">'+cells(numbers,line)+'</row>');
  if(i%30===0){progress(i,list.length);await new Promise(resolve=>setTimeout(resolve,0))}
 }
 const last=list.length+1;
 const note='¹ За объект, для аренды за месяц. Снимок '+data.stamp+'. '+(scenario?'Ремонт '+scenario.repair+' ₽, расходы '+scenario.cost+' ₽/мес., налог '+scenario.tax+'%, простой '+scenario.vacant+' мес.':'');
 rowsXML.push('<row r="'+(last+1)+'" ht="32" customHeight="1">'+cells([note],last+1)+'</row>');
 const files=['/xl/workbook.xml','/xl/worksheets/sheet1.xml','/xl/styles.xml'];
 if(draw.length){
  files.push('/xl/drawings/drawing1.xml');
  sheetRels.push(relationship('images','drawing','../drawings/drawing1.xml'));
  put('xl/drawings/drawing1.xml','<xdr:wsDr xmlns:xdr="'+ns+'drawingml/2006/spreadsheetDrawing" xmlns:a="'+ns+'drawingml/2006/main" xmlns:r="'+rel+'">'+draw.join('')+'</xdr:wsDr>');
  rels('xl/drawings/_rels/drawing1.xml.rels',imageRels)
 }
 put('[Content_Types].xml','<Types xmlns="'+ns+'package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Default Extension="jpg" ContentType="image/jpeg"/>'+
 files.map((name,i)=>'<Override PartName="'+name+'" ContentType="application/vnd.openxmlformats-officedocument.'+(formats[i]==='drawing'?'drawing':'spreadsheetml.'+types[i])+'+xml"/>').join('')+'</Types>');
 rels('_rels/.rels',[relationship('book','officeDocument','xl/workbook.xml')]);
 rels('xl/_rels/workbook.xml.rels',[relationship('offers','worksheet','worksheets/sheet1.xml'),relationship('design','styles','styles.xml')]);
 if(sheetRels.length)rels('xl/worksheets/_rels/sheet1.xml.rels',sheetRels);
 put('xl/workbook.xml','<workbook xmlns="'+sheet+'" xmlns:r="'+rel+'"><sheets><sheet name="Подборка" sheetId="1" r:id="offers"/></sheets></workbook>');
 put('xl/styles.xml','<styleSheet xmlns="'+sheet+'"><fonts count="3"><font><sz val="11"/><name val="Calibri"/></font><font><b/><color rgb="FFFFFFFF"/></font><font><u/><color rgb="FF00776D"/></font></fonts><fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF173951"/></patternFill></fill></fills><borders count="1"><border/></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="4">'+[0,1,0,2].map((f,i)=>'<xf numFmtId="0" borderId="0" xfId="0" fontId="'+f+'" fillId="'+(i===1?2:0)+'" applyFont="1" applyFill="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>').join('')+'</cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>');
 put('xl/worksheets/sheet1.xml','<worksheet xmlns="'+sheet+'" xmlns:r="'+rel+'"><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><cols>'+
 widths.map((v,i)=>'<col min="'+(i+1)+'" max="'+(i+1)+'" width="'+v+'" customWidth="1"/>').join('')+'</cols><sheetData>'+rowsXML.join('')+'</sheetData><autoFilter ref="A1:O'+last+'"/><mergeCells count="1"><mergeCell ref="A'+(last+1)+':O'+(last+1)+'"/></mergeCells>'+
 (links.length?'<hyperlinks>'+links.join('')+'</hyperlinks>':'')+(draw.length?'<drawing r:id="images"/>':'')+'</worksheet>');
 progress(list.length,list.length);
 return {photos:draw.length,file:await zip.generateAsync({type:'blob',compression:'DEFLATE',mimeType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'})}
}
