"""Автономный отчёт по JSON из audit_quality.py. Данные не покидают компьютер."""
import csv
from datetime import datetime
import json
from pathlib import Path
import sys


LABELS = ["ID","Площадка","Активность","Сделка","Площадь, м²","Этаж","Этажей","Год","Потолок, м",
          "Мощность, кВт","Нагрузка, т/м²","Цена, ₽","Основа","Период","Ставка, ₽/м²","Период ставки"]
PAGE = """<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>REMA · Проверка качества базы</title>
<style>
*{box-sizing:border-box}body{margin:0;color:#152d40;background:#f3f6f9;font:15px/1.5 'Segoe UI',sans-serif}
header{background:#112e40;color:white;padding:28px 0 42px}main,header>div{max-width:1220px;margin:auto;padding:0 24px}
h1{font-size:30px;margin:9px 0 0}h2{font-size:21px;margin:20px 0 10px}p{margin:7px 0 12px;color:#516678}
small{font-size:13px;color:#536978}header small{color:#abd2e3}b{color:#056e66}
#stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin:-21px 0 22px}
article,details,.box{background:white;border:1px solid #dfe7ec;border-radius:12px;padding:14px 19px;margin-bottom:8px}
article strong{display:block;font-size:26px;font-variant-numeric:tabular-nums}nav{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:15px}
button,input,select{font:inherit;border:1px solid #ccdbe2;background:white;border-radius:8px;padding:9px 14px;color:#143249}
button,summary,select{cursor:pointer}button.on,button:hover{background:#00776a;color:white;border-color:#00776a}
summary{font-weight:600}summary span{float:right;color:#9c5108;margin-left:10px}summary span.ok{color:#087567}
details[open] summary{margin-bottom:13px}details[open]{border-color:#9bbfbe}
.scroll{overflow:auto;max-height:440px}table{border-collapse:collapse;font-size:14px;width:100%;font-variant-numeric:tabular-nums}
td,th{white-space:nowrap;padding:9px 11px;text-align:right;border-bottom:1px solid #e8eef2}
td:first-child,th:first-child{text-align:left}th{position:sticky;top:0;background:#eaf1f5;color:#375469}
tr:hover td{background:#f3fbf9}.tag{display:inline-block;padding:4px 10px;margin:3px;background:#edf3f7;border-radius:6px}
footer{padding:24px 0 45px;color:#536978}.tools{display:flex;gap:12px;flex-wrap:wrap;align-items:center;margin-bottom:16px}
input{max-width:100%}input[type=checkbox]{accent-color:#00776a}#view{min-height:320px}
@media(max-width:600px){main,header>div{padding:0 12px}article,details,.box{padding:12px}#stats{grid-template-columns:1fr 1fr}}
</style>
<header><div><small>REMA &nbsp; / &nbsp; КАЧЕСТВО ДАННЫХ &nbsp; · &nbsp; __TIME__ &nbsp; ТОМСК</small>
<h1>Проверка базы объявлений</h1></div></header>
<main><div id="stats"></div><nav id="nav"></nav><div id="view"></div>
<footer>Снимок __DB__ на __TIME__ по Томску. Проверки выполнены в одном режиме чтения PostgreSQL.
Значения сверены по правилам формата, диапазона и согласованности. Сайты и правоустанавливающие документы отдельно не сверялись.
Одна запись может встречаться в нескольких проверках. В отчёте нет исходных описаний, адресов, имён или данных входа.</footer></main>
<script type="application/json" id="snapshot">__DATA__</script>
<script>
const data=JSON.parse(document.getElementById('snapshot').textContent), $=id=>document.getElementById(id);
const esc=x=>String(x??'—').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;');
const n=x=>x.toLocaleString('ru-RU'),sum=xs=>xs.reduce((a,b)=>a+b,0);
const names=__LABELS__,records=new Map(data.metrics.map(a=>[a[0],a]));
const labels={true:'Активно',false:'Снято',sale:'Продажа',rent:'Аренда',month:'Месяц',year:'Год',total:'За объект',per_sqm:'За м²'};
function grid(head, rows){return '<div class="scroll"><table><thead><tr>'+head.map(c=>'<th>'+esc(c)+'</th>').join('')+
'</tr></thead><tbody>'+rows.map(r=>'<tr>'+r.map(c=>'<td>'+esc(c)+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>'}
function fold(title,count,html){return '<details><summary><span class="'+(count?'':'ok')+'">'+n(count)+'</span>'+esc(title)+'</summary>'+html+'</details>'}
function cards(){const list=[['Таблиц',data.tables.length],['Столбцов',sum(data.tables.map(t=>t.columns.length))],
 ['Объявлений',data.metrics.length],['Активно',sum(data.sources.map(a=>a[2]))],['Записей цен',data.tables.find(t=>t.name==='public.price_history').count],
 ['Потерянных ссылок',sum(data.links.map(a=>a[3]))]];
 $('stats').innerHTML=list.map(([t,v])=>'<article><small>'+t+'</small><strong>'+n(v)+'</strong></article>').join('')}
function recordTable(ids){return grid(names,ids.map(id=>records.get(id)).filter(Boolean).map(row=>row.map((v,i)=>[2,3,12,13,15].includes(i)?labels[v]??v:v)))}
function checks(){
 $('view').innerHTML='<div class="tools"><input type="search" id="query" placeholder="ID или текст проверки"><label><input id="zeros" type="checkbox"> Показать и нулевые результаты</label></div><div id="list"></div>';
 function show(){const q=$('query').value.trim().toLowerCase(),id=Number(q),groups=new Map();
 for(const [group,title,unit,ids] of data.checks){
 if(!ids.length&&!$('zeros').checked)continue;
 if(id ? unit!=='объявления'||!ids.includes(id) : !title.toLowerCase().includes(q))continue;
 if(!groups.has(group))groups.set(group,[]);
 groups.get(group).push([title,unit,id?[id]:ids])}
 let html=id&&records.has(id)?recordTable([id]):'';
 for(const [g,rules] of groups){html+='<h2>'+esc(g)+'</h2>';
 for(const [t,u,ids] of rules){html+=fold(t,ids.length,'<small>'+esc(u==='объявления'?'ID объявлений':u)+'</small><div class="result"></div>')}}
 $('list').innerHTML=html||'<p>Совпадений нет.</p>';
 let idx=0; const rules=Array.from(groups.values()).flat();
 for(const e of $('list').querySelectorAll('details')){const [,u,ids]=rules[idx++];e.ontoggle=()=>{
 const el=e.querySelector('.result'); if(!e.open||el.innerHTML)return;
 el.innerHTML=!ids.length?'Отклонений нет':u==='объявления'?recordTable(ids):'<div class="scroll">'+ids.map(v=>'<span class="tag">'+esc(v)+'</span>').join('')+'</div>'}}}
 $('query').oninput=show;$('zeros').onchange=show;show()}
function overview(){
 const count=t=>data.checks.find(a=>a[1].startsWith(t))[3].length;
 $('view').innerHTML='<div class="box"><h2>Площадки</h2>'+grid(['Источник','Всего','Активно','Продажа','Аренда','Без цены'],data.sources)+
 '<p>Столбцы продажи и аренды включают снятые объявления. Знак «—» в деталях означает отсутствие значения.</p></div>'+
 '<h2>С чего начать проверку</h2>'+
 '<article><b>Характеристики объектов</b><p>Год более чем на 10 лет вперёд — '+count('Год постройки более')+
 '. Мощность неположительна или равна пределу целого числа — '+count('Неположительная мощность')+
 '. Нагрузка совпала с мощностью в '+count('Нагрузка совпала')+' случаях. Сверьте кВт и т/м² с исходной карточкой. Совпадение чисел само по себе не доказывает ошибку.</p></article>'+
 '<article><b>Цены и расчёты</b><p>Аренда без периода у последней цены — '+count('Аренда без периода')+
 ', из них активных — '+count('Активная аренда')+'. Не подставляйте месяц автоматически. Уточните период и основу цены до расчёта ставки. Цена 1 ₽ — '+count('Цена 1 рубль в')+
 '. Проверьте, указана ли она за весь объект или за м². При сверке ставок год и месяц приведены к одному периоду.</p></article>'+
 '<article><b>География и справочники</b><p>Нулевые пары координат — '+count('Координаты объекта')+
 '. Адрес не распознан или неоднозначен — '+count('Адрес не распознан')+'. Строк в gar_object — '+n(data.tables.find(t=>t.name==='public.gar_object').count)+
 '. Отсутствие подтверждения ГАР само по себе не доказывает ошибку адреса. Вариантов записи ИЖС, ЛПХ и садоводства для проверки — '+count('Разная запись ИЖС')+
 '. Для гектаров принят код hectare, площадь объекта хранится в м².</p></article>'+
 '<article><b>Как читать результаты</b><p>Раздел «Проверки» содержит ID и показатели. Пересечения правил не суммируйте. Пропуски, редкие значения, одинаковые цены при разных условиях и адреса без объекта требуют разного подхода. Текст объявления мог измениться после обработки моделью.</p></article>'}
function profile(){
 $('view').innerHTML='<p>Всего строк — '+n(sum(data.tables.map(t=>t.count)))+'. Ячеек с учётом NULL — '+n(sum(data.tables.map(t=>t.count*t.columns.length)))+
 '. Справа от таблицы указано число строк. Для служебных данных приведена статистика без вывода значений. Технические строки PostGIS могут содержать пробелы.</p><input id="field" placeholder="Таблица или поле"><div id="tables"></div>';
 function fill(){const q=$('field').value.toLowerCase();$('tables').innerHTML=data.tables.map(t=>{
 const fields=t.columns.filter(c=>t.name.includes(q)||c[0].includes(q));
 return !fields.length?'':fold(t.name,t.count,grid(['Поле','Тип','Заполнено','NULL','Различных','Пустых','Пробелы по краям','Маркеры / �','Мин.','Макс.'],fields.map(([name,type,nullable,used,uniq,empty,spaces,bad,min,max])=>[name,type,used,t.count-used,uniq,empty,spaces,bad,min,max]))) }).join('')}
 $('field').oninput=fill;fill()}
function categories(){$('view').innerHTML=Object.entries(data.categories).map(([field,rows])=>'<article><b>'+esc(field)+'</b><p>'+rows.map(([v,c])=>'<span class="tag">'+esc(v??'NULL')+' · '+n(c)+'</span>').join('')+'</p></article>').join('')}
function links(){$('view').innerHTML='<h2>Внешние ключи</h2>'+grid(['Ограничение','Таблица','Ссылка на','Потеряно'],data.links)+
 '<h2>Служебные таблицы</h2><p>Проверены порядок дат, сроки и неотрицательность счётчиков и сумм, где эти поля есть. Персональные данные и содержимое ключей не выводятся.</p>'+grid(['Таблица','Отклонений'],Object.entries(data.service))}
for(const [title,fn] of Object.entries({'Обзор':overview,'Проверки и ID':checks,'Все столбцы':profile,'Справочники':categories,'Связи':links})){
 let b=document.createElement('button');b.textContent=title;b.onclick=()=>{for(const t of $('nav').children)t.className='';b.className='on';fn()};$('nav').append(b)}
cards();$('nav').children[0].click();
</script></html>"""


def render(data, folder):
    folder.mkdir(exist_ok=True, parents=True)
    time = datetime.fromisoformat(data["time"]).strftime("%d.%m.%Y %H:%M:%S")
    from html import escape
    html = PAGE.replace("__TIME__", time).replace("__DB__", escape(data["database"]))
    html = html.replace("__LABELS__", json.dumps(LABELS,ensure_ascii=False))
    payload = json.dumps(data,ensure_ascii=False,separators=(",",":")).replace("<","\\u003c")
    (folder/"REMA-audit.html").write_text(html.replace("__DATA__", payload), encoding="utf-8")
    metrics = {row[0]:row[1:] for row in data["metrics"]}
    with (folder/"REMA-checks.csv").open("w",encoding="utf-8-sig",newline="") as stream:
        writer=csv.writer(stream,delimiter=";")
        writer.writerow(["Раздел","Проверка","Тип ID",*LABELS])
        for group,title,unit,ids in data["checks"]:
            for key in ids:
                values = metrics.get(key,[]) if unit=="объявления" else []
                row = [group,title,unit,key,*values,*([None]*(len(LABELS)-1-len(values)))]
                writer.writerow(["'"+v if isinstance(v,str) and v.startswith(("=","+","-","@")) else v for v in row])


if __name__=="__main__":
    source=Path(sys.argv[1])
    render(json.loads(source.read_text(encoding="utf-8-sig")), source.parent)
