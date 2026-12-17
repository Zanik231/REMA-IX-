from pathlib import Path
from docx import Document
from docx.shared import Cm, Pt, RGBColor
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

OUT = Path(__file__).resolve().parent
doc = Document()
s = doc.sections[0]
s.page_width, s.page_height = Cm(21), Cm(29.7)
s.top_margin = s.bottom_margin = Cm(1.6)
s.left_margin = s.right_margin = Cm(1.9)
for name, size in [('Normal', 11), ('Title', 23), ('Subtitle', 11), ('Heading 1', 14)]:
    st = doc.styles[name]
    st.font.name, st.font.size = 'Calibri', Pt(size)
    st.font.color.rgb = RGBColor(0, 0, 0)
    st.paragraph_format.space_after = Pt(5)
    st.paragraph_format.line_spacing = 1.04
for st in doc.styles:
    for b in list(st.element.iter(qn('w:pBdr'))):
        b.getparent().remove(b)
doc.core_properties.title = 'НДС в каталоге недвижимости'
doc.core_properties.subject = 'Техническое задание для сайта LandScope'

def p(text, style=None):
    return doc.add_paragraph(text, style)

def h(text):
    doc.add_heading(text, 1)

def t(headers, rows, widths):
    tab = doc.add_table(rows=1, cols=len(headers))
    tab.style, tab.autofit = 'Table Grid', False
    for c, text in zip(tab.rows[0].cells, headers):
        c.text = text
        sh = OxmlElement('w:shd')
        sh.set(qn('w:fill'), 'EAF0F6')
        c._tc.get_or_add_tcPr().append(sh)
        for run in c.paragraphs[0].runs:
            run.bold = True
    for row in rows:
        for c, text in zip(tab.add_row().cells, row):
            c.text = text
    for row in tab.rows:
        row._tr.get_or_add_trPr().append(OxmlElement('w:cantSplit'))
        for i, c in enumerate(row.cells):
            c.width = Cm(widths[i])
            for para in c.paragraphs:
                para.paragraph_format.space_before = Pt(3)
                para.paragraph_format.space_after = Pt(3)
                for run in para.runs:
                    run.font.size = Pt(10)
    tab.rows[0]._tr.get_or_add_trPr().append(OxmlElement('w:tblHeader'))

p('НДС в каталоге недвижимости', 'Title')
p('Техническое задание для сайта LandScope · 2 декабря 2026', 'Subtitle')
p('Добавить признак включения НДС в цену объявления: передавать из БД в API, показывать на сайте, использовать в фильтрах и включать в выгрузку. Источник данных — парсер; сайт не определяет НДС по описанию самостоятельно.')
h('1 Контракт данных')
p('Поле БД: public.spec_market_deal.has_nds. Поле ответа API: hasNds, тип boolean | null. Передавать его для каждого объявления во всех используемых ответах каталога и поиска, включая источники объединённых объявлений.')
t(['БД и API', 'Подпись на сайте и в выгрузке'], [
    ('true', 'НДС включён в цену'),
    ('false', 'НДС не включён / не облагается'),
    ('null', 'НДС не указан'),
], [4.2, 13])
p('false объединяет два случая: налог не включён в цену либо объект не облагается НДС. Текущая БД их не различает. null означает отсутствие достоверного результата; не заменять его на false.')
h('2 Что изменить в API')
for text in [
    'В backend/app/repositories/listings.py добавить deal.has_nds AS "hasNds" в выборку объявлений. Использовать ту же связанную запись spec_market_deal, что и для остальных условий сделки.',
    'В backend/app/services/listings.py передавать поле при нормализации; в backend/app/schemas/listing.py добавить hasNds: bool | None = None. Проверить обе схемы ответа: каталог и постраничный поиск.',
    'В схему фильтров и обработчики запросов добавить nds со значениями all, included, excluded, unknown. По умолчанию all. Некорректное значение возвращает ошибку валидации.',
]:
    p(text, 'List Number')
t(['Фильтр nds', 'Условие отбора'], [
    ('all', 'Без ограничения по НДС'),
    ('included', 'hasNds строго true'),
    ('excluded', 'hasNds строго false'),
    ('unknown', 'hasNds равно null, включая отсутствие записи сделки'),
], [4.2, 13])
p('Не использовать Boolean(value), value || false или COALESCE(has_nds, false): такие преобразования смешивают состояния. Значение false должно сохраняться при сериализации и фильтрации.')

doc.add_page_break()
h('3 Что изменить на фронтенде')
for text in [
    'В карточке объявления добавить подпись НДС рядом с ценой. В таблице и подробностях объекта добавить поле «НДС». Использовать единую функцию форматирования трёх состояний из раздела 1.',
    'В фильтрах добавить список «НДС»: «Все», «Включён в цену», «Не включён / не облагается», «Не указан». Выбор по умолчанию — «Все». Показывать активный фильтр и поддержать его сброс.',
    'В каталоге с фильтрацией в браузере применять строгое сравнение hasNds. В режимах серверного поиска передавать nds в запросе. Фильтр должен совместно работать с категорией, ценой, источником, операцией и местоположением.',
    'Не менять цену объявления и цену за м². Не начислять и не вычитать НДС автоматически, не подставлять ставку налога. При смене фильтра пересчитывать результаты, счётчики и статистику по тому же набору объектов.',
    'В объединённой карточке показывать НДС выбранного предложения. Для каждого источника сохранять собственное значение. Не переносить НДС одного предложения на все источники и не подменять неизвестное значение соседним.',
]:
    p(text, 'List Number')
h('4 Выгрузка и точки изменений')
p('Добавить колонку «НДС» в выгрузку сайта с подписями из раздела 1. Выгружать тот же набор объявлений, который отобран с учётом фильтра nds. Проверить серверную выгрузку и используемые клиентские варианты экспорта.')
p('Основные файлы: frontend/js/catalog.js, frontend/js/script.js, используемые модули report/analogs и экспорта; backend/app/schemas/listings.py, routers/catalog.py, services/listings.py и services/exports.py. Обновить контракт в docs/FRONTEND_API.md.')
h('5 Критерии приёмки')
for text in [
    'Тестовые объявления с true, false и null показывают три разные подписи. false не исчезает и не превращается в «Не указан». Отсутствующее поле в старом ответе отображается как «Не указан».',
    'Каждый вариант фильтра возвращает только соответствующие объявления; «Все» и сброс восстанавливают полный набор. Фильтрация одинакова в браузере, API и выгрузке.',
    'Цена, цена за м² и история цен не меняются от добавления поля НДС. Признак корректно сохраняется после обновления страницы и переключения вида каталога.',
    'На реальных объявлениях Ру09, Циана и Авито значения сверены по цепочке БД → API → карточка → выгрузка. Отсутствующие состояния дополнительно проверены на тестовых данных.',
]:
    p(text, 'List Bullet')
p('Результат сдачи: изменения API и интерфейса, обновлённая документация, примеры ответов с тремя состояниями, ссылки на проверенные объявления и образец выгрузки.')
doc.save(OUT / 'Website_VAT_TZ.docx')
print(OUT / 'Website_VAT_TZ.docx')
