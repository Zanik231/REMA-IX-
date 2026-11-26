const fs=require('node:fs/promises');
const {createRequire}=require('node:module');
const req=createRequire('C:/Program Files/WindowsApps/OpenAI.CodexPrimaryRuntime.v26-1123-915-0_26.1123.915.0_x64__3k8sg7r9htsxt/dependencies/node/node_modules/runtime.cjs');
const {Workbook,SpreadsheetFile}=req('@oai/artifact-tool');
const wb=Workbook.create(), out=__dirname;
const sum=wb.worksheets.add('Бюджет'), srv=wb.worksheets.add('Сервер'), col=wb.worksheets.add('Colocation');
const money='#,##0;(#,##0);"—"';
function v(s,a,x){s.getRange(a).values=[[x]];}
function f(s,a,x){s.getRange(a).formulas=[[x]];}
function band(s,a){s.getRange(a).format.fill='#203B62';s.getRange(a).format.font={name:'Arial',size:11,bold:true,color:'#FFFFFF'};}
function setup(s,title){s.showGridLines=false;s.getRange('A1:H40').format.font={name:'Arial',size:11,color:'#17243B'};s.getRange('A1:H40').format.rowHeight=27;s.getRange('A1:H40').format.verticalAlignment='center';v(s,'A2',title);s.getRange('A2').format.font={name:'Arial',size:16,bold:true};['A: A'].length;for(const [c,w] of [['A:A',40],['B:B',12],['C:C',17],['D:D',19],['E:E',23],['F:F',3],['G:G',85],['H:H',65]])s.getRange(c).format.columnWidth=w;v(s,'A4','Оценка на 24.11.2026 • рубли');s.tabColor='#52739D';}
setup(srv,'REMA • покупка сервера');
v(srv,'G4','Бюджетная смета, не коммерческое предложение. НДС отдельно не выделен.');
v(srv,'A5','Лимит на сервер');f(srv,'D5','=D28');v(srv,'A6','С учётом домашнего ИБП');f(srv,'D6','=D31');
srv.getRange('A8:E8').values=[['Статья','Кол-во','Цена, ₽','Сумма, ₽','Основание']];band(srv,'A8:E8');v(srv,'G8','Примечание');v(srv,'H8','Источник');
const r='https://www.regard.ru';
const items=[
['Ryzen 7 7700 OEM',1,18240,'Цена сайта','8 ядер / 16 потоков',r+'/product/73871/processor-amd-ryzen-7-7700-oem'],
['Материнская плата AM5 / B650',1,20000,'Оценка','Два M.2, Ethernet; модель и QVL памяти уточнить','Плановая оценка'],
['DDR5 Crucial 64 ГБ (2×32)',1,119630,'Цена сайта','CT2K32G56C46U5; найденный ориентир, не минимум рынка',r+'/product/776503/operativnaia-pamiat-64gb-ddr5-5600mhz-crucial-ct2k32g56c46u5-2x32gb-kit'],
['RTX 5060 Ti 16 ГБ',1,97990,'Цена каталога','MSI SHADOW 2X OC PLUS; габариты и кабель питания проверить',r+'/reciept/34841517/videokarty-geforce-rtx-5060-ti-16-gb'],
['NVMe Kingston KC3000 2 ТБ',2,44020,'Цена сайта','Два диска в зеркале: полезно около 2 ТБ. Зеркало не заменяет бэкап.',r+'/product/413497/nakopitel-ssd-2tb-kingston-kc3000-skc3000d-2048g'],
['Chenbro RM41300-F2-U3, без БП',1,19920,'Цена сайта','RM41300H11*13719; совместимость полной сборки не подтверждена',r+'/product/246273/servernyi-korpus-chenbro-rm41300-f2-u3'],
['БП Corsair RM750e 750 Вт',1,16320,'Цена сайта','Один БП; номинал не равен фактическому потреблению',r+'/product/521804/blok-pitaniia-750w-corsair-rm750e-cp-9020295-uk'],
['Воздушный кулер AM5',1,6000,'Оценка','Подобрать по высоте и креплению под корпус','Плановая оценка'],
['Вентиляторы / кабели',1,4000,'Оценка','Дополнение штатной системы охлаждения','Плановая оценка'],
['Рельсы / крепёж',1,10000,'Оценка','Совместимые с корпусом и стойкой выбранного ЦОД','Плановая оценка; цена не подтверждена'],
['Внешний IP-KVM',1,20000,'Оценка','BIOS, консоль и питание удалённо; комплект уточнить','Плановая оценка; плата B650 без IPMI'],
['Сборка и проверка под нагрузкой',1,8000,'Оценка','Память, диски, охлаждение CPU/GPU, удалённый перезапуск','Плановая оценка'],
['Доставка комплектующих в Томск',1,5000,'Оценка','Условия и страхование уточнить','Плановая оценка'],
['Лицензия ОС Windows',1,25000,'Резерв','Редакцию и условия использования уточнить; при подходящей имеющейся лицензии исключить','Плановый резерв, предложение не получено']];
items.forEach((x,i)=>{let n=i+9;srv.getRange(`A${n}:C${n}`).values=[[x[0],x[1],x[2]]];f(srv,`D${n}`,`=B${n}*C${n}`);v(srv,`E${n}`,x[3]);v(srv,`G${n}`,x[4]);v(srv,`H${n}`,x[5]);});
v(srv,'A24','Итого по статьям');f(srv,'D24','=SUM(D9:D22)');v(srv,'A25','Резерв изменения цен');v(srv,'C25',0.1);v(srv,'A26','Резерв, руб.');f(srv,'D26','=D24*C25');v(srv,'A27','Сервер с резервом');f(srv,'D27','=SUM(D24,D26)');v(srv,'A28','Лимит закупки сервера');f(srv,'D28','=ROUNDUP(D27/10000,0)*10000');v(srv,'A30','ИБП для работы дома');v(srv,'D30',30000);v(srv,'G30','Плановый резерв: мощность, автономность и совместимость с БП уточнить. В ЦОД не переносится.');v(srv,'A31','Сервер + домашний ИБП');f(srv,'D31','=SUM(D28,D30)');
v(srv,'G33','Один сервер на настольной платформе: без ECC и резервных БП в смете.');v(srv,'G34','Не финальная спецификация: подтвердить GPU, кулер, БП, рельсы и приём сборки в ЦОД.');v(srv,'G35','Память и SSD дают большой вклад в бюджет; проверить альтернативные предложения перед закупкой.');
srv.getRange('C9:D31').setNumberFormat(money);srv.getRange('C25').setNumberFormat('0.0%');srv.getRange('D5:D6').setNumberFormat(money);srv.getRange('B9:C22').format.font.color='#2454C6';srv.getRange('G9:H22').format.wrapText=true;srv.getRange('A9:H22').format.rowHeight=48;band(srv,'A28:E28');band(srv,'A31:E31');

setup(col,'REMA • colocation в Томске');v(col,'G4','Расходы начинаются только после переезда. Коммерческое предложение не получено.');v(col,'A5','Плановый лимит в месяц');f(col,'D5','=D18');v(col,'A6','12 месяцев размещения');f(col,'D6','=D20');col.getRange('A8:E8').values=[['Показатель','Единица','','Значение','Основание']];band(col,'A8:E8');v(col,'G8','Условия / ограничения');v(col,'H8','Источник');
const np='https://netpoint-dc.com/colocation.html', price='https://netpoint-dc.com/price', tn='https://truenetwork.ru/service/tomsk/colocation/';
const ci=[
[9,'Размер сервера','U',4,'Допущение','Корпус 4U',''],
[10,'NetPoint: ставка за юнит','₽/U/мес.',5100,'Тариф сайта','Внешний интернет до 100 Мбит/с',np],
[11,'Размещение сервера 4U','₽/мес.','=D9*D10','Расчёт','4 × 5 100; итог и условия питания подтвердить у оператора',''],
[12,'Объём резервных копий','ГБ',1000,'Допущение','БД и медиа; корректировать по фактическому росту архива',''],
[13,'Холодное хранилище NetPoint','₽/ГБ/мес.',1.1,'Прайс сайта','Подарочные 50 ГБ не вычитаются: консервативный расчёт',price],
[14,'Хранение резервных копий','₽/мес.','=D12*D13','Расчёт','Бэкап в том же ЦОД не закрывает риск потери всей площадки',''],
[15,'Резерв на работы инженеров','₽/мес.',2000,'Резерв','Это плановая сумма, не абонентский тариф администрирования',''],
[16,'Базовые расходы с бэкапом','₽/мес.','=SUM(D11,D14,D15)','Расчёт','Без расширения внешнего канала и возможной доплаты за питание',''],
[17,'Резерв на канал и питание','₽/мес.',11500,'Резерв','Не подтверждённый тариф; после предложения оператора может вырасти',''],
[18,'Плановый лимит в месяц','₽/мес.','=SUM(D16,D17)','Бюджетный лимит','С резервами, до получения коммерческого предложения',''],
[19,'Период размещения','мес.',12,'Допущение','12 месяцев после фактического переезда',''],
[20,'Бюджет за период','₽','=D18*D19','Расчёт','Без разового переезда',''],
[21,'Перевозка / переезд / настройка','₽ разово',10000,'Резерв','Ставка установки NetPoint — 0; здесь собственные работы и перевозка',np]];
ci.forEach(([n,a,b,d,e,g,h])=>{v(col,`A${n}`,a);v(col,`B${n}`,b);if(typeof d==='string')f(col,`D${n}`,d);else {v(col,`D${n}`,d);col.getRange(`D${n}`).format.font.color='#2454C6';}v(col,`E${n}`,e);v(col,`G${n}`,g);v(col,`H${n}`,h);});
v(col,'A24','Альтернатива: TrueNetwork');v(col,'G24','Базовая цена размещения 4U не отобразилась; общий итог не рассчитан.');v(col,'H24',tn);
v(col,'A25','Общий интернет 1 Гбит/с');v(col,'D25',1300);v(col,'G25','AS49673; включено 40 ТБ/мес. Это дополнение, не полная цена размещения.');
v(col,'A26','Дополнительные 100 Вт');v(col,'D26',1100);v(col,'G26','База 300 Вт; до 500 Вт предварительно два шага.');
v(col,'A27','Аренда постоянного IP-KVM');v(col,'D27',2400);v(col,'G27','Вместо собственного IP-KVM; повторно в расчёт не включено.');
v(col,'G29','NetPoint: прайс говорит >500 Вт по номиналу БП — индивидуально; сайт пишет >500 W/unit.');v(col,'G30','Для БП 750 Вт подтвердить тариф письменно, даже если фактическое потребление ниже.');v(col,'G31','Уточнить НДС, допуск GPU, рельсы, внешний 1 Гбит/с, гарантии полосы и превышение трафика.');v(col,'G32','Цены как опубликованы. TrueNetwork указывает НДС 20%; актуальность уточнить.');
col.getRange('D5:D27').setNumberFormat(money);col.getRange('D13').setNumberFormat('0.00');col.getRange('A9:H21').format.rowHeight=44;col.getRange('G9:H21').format.wrapText=true;band(col,'A18:E18');band(col,'A20:E20');

setup(sum,'REMA • бюджет сервера и размещения');sum.tabColor='#203B62';sum.getRange('A:A').format.columnWidth=52;sum.getRange('B:B').format.columnWidth=20;v(sum,'G4','План денежных расходов; цены не зарезервированы, НДС отдельно не выделен.');sum.getRange('A6:B6').values=[['Статья','Лимит, ₽']];band(sum,'A6:B6');
const sr=[
[7,'Сервер с резервом',"='Сервер'!D28"],
[8,'Домашний ИБП, отдельно',"='Сервер'!D30"],
[9,'Разовый переезд в ЦОД',"='Colocation'!D21"],
[10,'Colocation: ежемесячно после переезда',"='Colocation'!D18"],
[11,'Colocation: 12 месяцев',"='Colocation'!D20"],
[12,'Покупка + ИБП + переезд + 12 мес. ЦОД','=SUM(B7:B9,B11)']];
sr.forEach(([n,a,x])=>{v(sum,`A${n}`,a);f(sum,`B${n}`,x);});band(sum,'A12:B12');sum.getRange('B7:B12').setNumberFormat(money);
v(sum,'A15','Смешанный первый год: пример');v(sum,'G15','Меняйте месяцы дома и в ЦОД; расходы на размещение до переезда не начисляются.');
for(const [n,a,x] of [[16,'Месяцев дома',6],[17,'Месяцев в ЦОД',6],[18,'Средняя мощность дома, Вт',200],[19,'Электричество, ₽/кВт·ч',7],[20,'Часов в расчётном месяце',720]]){v(sum,`A${n}`,a);v(sum,`B${n}`,x);}
v(sum,'G18','200 Вт — допущение, заменить замером среднего потребления из розетки.');v(sum,'G19','7 ₽/кВт·ч — допущение, не подтверждённый тариф Томска; заменить по квитанции.');
v(sum,'A21','Электричество за период дома');f(sum,'B21','=B16*B18/1000*B19*B20');v(sum,'A22','Colocation за период');f(sum,'B22','=B17*B10');v(sum,'A23','Переезд при наличии месяцев в ЦОД');f(sum,'B23','=IF(B17>0,B9,0)');v(sum,'A24','Смешанный год: суммарный бюджет');f(sum,'B24','=SUM(B7:B8,B21:B23)');band(sum,'A24:B24');sum.getRange('B21:B24').setNumberFormat(money);sum.getRange('B16:B20').format.font.color='#2454C6';
v(sum,'G7','Лимит сервера округлён вверх до 10 тыс. ₽; резерв изменения цен 10%.');v(sum,'G8','Ранняя оценка 240–280 тыс. ₽ заменена этой сметой по отдельным позициям.');v(sum,'G9','В закупке два SSD по 2 ТБ вместо одного: полезная ёмкость зеркала около 2 ТБ.');v(sum,'G10','35 тыс. ₽/мес. — лимит с резервами, не подтверждённый тариф внешнего гигабита.');v(sum,'G26','Не включены зарплата, новый домашний интернет, домен, платные API/прокси и усиленная DDoS-защита.');v(sum,'G27','Добавить отдельно при необходимости: это смета инфраструктуры, а не всего проекта REMA.');v(sum,'G28','Совместимость комплектующих и условия ЦОД подтвердить перед закупкой.');
for(const s of [srv,col]){s.getRange('E9:E31').format.horizontalAlignment='center';s.getRange('A8:E8').format.horizontalAlignment='center';}
sum.getRange('A6:B6').format.horizontalAlignment='center';
wb.recalculate();
(async()=>{
 console.log((await wb.inspect({kind:'table',range:'Бюджет!A6:B24',include:'values,formulas',tableMaxRows:24,tableMaxCols:2})).ndjson);
 console.log((await wb.inspect({kind:'match',searchTerm:'#REF!|#DIV/0!|#VALUE!|#NAME\\?|#NUM!|#SPILL!|#CALC!',options:{useRegex:true,maxResults:30},summary:'Formula errors'})).ndjson);
 console.log('TOTALS',srv.getRange('D24:D28').values,sum.getRange('B24').values);
 v(sum,'B17',0);wb.recalculate();console.log('No colocation months:',sum.getRange('B23:B24').values);v(sum,'B17',6);wb.recalculate();
 for(const [s,a] of [['Бюджет','A2:B24'],['Сервер','A8:E31'],['Colocation','A8:E27']]){let img=await wb.render({sheetName:s,range:a,scale:1.4,format:'png'});await fs.writeFile(`${out}/${s}.png`,new Uint8Array(await img.arrayBuffer()));}
 const x=await SpreadsheetFile.exportXlsx(wb);await x.save(`${out}/REMA_смета_сервер_colocation_2026-11-24.xlsx`);console.log('SAVED',out);
})().catch(e=>{console.error(e);process.exit(1);});
