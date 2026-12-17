from pathlib import Path
from docx import Document
from docx.shared import Cm, Pt, RGBColor
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

ROOT = Path(__file__).resolve().parent
doc = Document()
sec = doc.sections[0]
sec.page_height, sec.page_width = Cm(29.7), Cm(21)
sec.top_margin = sec.bottom_margin = Cm(1.7)
sec.left_margin = sec.right_margin = Cm(2)
normal = doc.styles['Normal']
normal.font.name = 'Calibri'
normal.font.size = Pt(11)
normal.paragraph_format.space_after = Pt(6)
normal.paragraph_format.line_spacing = 1.06
for name, size in [('Title', 23), ('Heading 1', 14), ('Heading 2', 12)]:
    st = doc.styles[name]
    st.font.name = 'Calibri'
    st.font.size = Pt(size)
    st.font.color.rgb = RGBColor(0, 0, 0)
    st.paragraph_format.space_before = Pt(10)
    st.paragraph_format.space_after = Pt(5)
doc.core_properties.title = 'Единые категории недвижимости на фронтенде'
doc.core_properties.subject = 'Техническое задание для разработчика фронтенда LandScope'

def p(text, style=None):
    return doc.add_paragraph(text, style)

def h(text):
    doc.add_heading(text, level=1)

def table(headers, rows, widths):
    t = doc.add_table(rows=1, cols=len(headers))
    t.autofit = False
    t.style = 'Table Grid'
    for i, label in enumerate(headers):
        t.rows[0].cells[i].text = label
    for values in rows:
        cells = t.add_row().cells
        for c, value in zip(cells, values):
            c.text = value
    for row in t.rows:
        pr = row._tr.get_or_add_trPr()
        pr.append(OxmlElement('w:cantSplit'))
        for i, cell in enumerate(row.cells):
            cell.width = Cm(widths[i])
            for para in cell.paragraphs:
                para.paragraph_format.space_after = Pt(4)
                para.paragraph_format.space_before = Pt(4)
                for run in para.runs:
                    run.font.size = Pt(10)
    for cell in t.rows[0].cells:
        shd = OxmlElement('w:shd')
        shd.set(qn('w:fill'), 'EAF0F6')
        cell._tc.get_or_add_tcPr().append(shd)
        for run in cell.paragraphs[0].runs:
            run.bold = True
    t.rows[0]._tr.get_or_add_trPr().append(OxmlElement('w:tblHeader'))
    return t

p('Единые категории недвижимости\nна фронтенде', 'Title')
p('Техническое задание · LandScope · 2 декабря 2026', 'Subtitle')
p('Привести фильтры и отображение коммерческой недвижимости к справочнику парсера. Пользователь должен видеть одинаковую категорию в каталоге, карточке объекта и выгрузке независимо от площадки объявления.')
h('1 Что нужно исправить')
p('Сейчас фронтенд использует собственные правила commercialCategory() и отдельные чекбоксы «База», «Гараж», «Залы». Парсер уже объединяет эти значения с основными категориями. Требуется убрать расхождение.')
h('2 Итоговые категории фильтра')
table(['Ключ', 'Название'], [
    ('nonresidential', 'Нежилое'), ('office', 'Офис'), ('retail', 'Торговля'),
    ('warehouse', 'Склад'), ('industrial', 'Производство'),
    ('business', 'Бизнес'), ('building', 'Здание'),
], [7, 10])
p('Убрать чекбоксы base, garage, hall. Добавить building, чтобы «Здание» соответствовало существующему справочнику парсера.')
h('3 Обязательные соответствия')
table(['Значение источника', 'Категория сервиса'], [
    ('Бытовые услуги, Зал, Залы', 'Нежилое'),
    ('Автосервис, Гараж, Гаражный бокс, База', 'Производство'),
    ('Общепит, Общественное питание', 'Торговля'),
], [10.5, 6.5])
p('Применять все остальные соответствия из общего справочника, включая уже нормализованные названия. Земельные типы, например «Мичуринский участок», этим заданием не преобразовывать.')

doc.add_page_break()
h('4 Как реализовать')
for text in [
    'Единый источник — Parser/rema_parser/property_types.json. Использовать поля key, name и aliases. Не вести отдельную ручную таблицу соответствий на фронтенде.',
    'Для текущего статического фронта при публикации автоматически копировать справочник в frontend/data/property_types.json. В браузере загружать его по /data/property_types.json до обработки объявлений. Добавить копирование в используемый сценарий публикации. Альтернатива — API, если это удобнее для проекта; потребуется задача бэкенду.',
    'В LandScope/frontend/js/catalog.js формировать commercialTypes из key и name справочника. Заменить регулярные выражения commercialCategory() поиском по name и aliases.',
    'Перед сравнением убрать пробелы по краям, объединить повторяющиеся пробелы, привести к нижнему регистру и заменить ё на е. Использовать точное совпадение нормализованного текста со справочником.',
    'Сохранить исходный objectType. Добавить categoryKey для фильтров и categoryLabel для подписи в интерфейсе. Обновить все места, где отображается категория в карточке, таблице и подробностях.',
]:
    p(text, 'List Number')
h('5 Поведение интерфейса')
for text in [
    'Несколько отмеченных категорий работают по условию «ИЛИ». Если ничего не выбрано, показывать все объявления текущего раздела.',
    'Фильтры и счётчики используют categoryKey. Счётчик каждой категории учитывает остальные действующие фильтры и не ограничивается выбранными категориями.',
    'Для неизвестного значения: categoryKey = null, categoryLabel = исходный objectType либо «Не указано», если поле пустое. Объект виден без выбора категорий. Не относить его автоматически к «Нежилому».',
    'При ошибке загрузки справочника показать ошибку с повторной загрузкой. Не подставлять прежние правила категоризации. Кнопки фильтрации включать после успешной загрузки справочника.',
]:
    p(text, 'List Bullet')
h('6 Критерии приёмки')
for text in [
    'В фильтре семь согласованных категорий; отдельных «База», «Гараж», «Залы» нет.',
    'Все строки таблицы соответствий проходят проверку; варианты регистра, пробелов и ё дают одинаковый результат.',
    'Выбор одной и нескольких категорий, сброс выбора и счётчики работают с остальными фильтрами.',
    'На реальных объявлениях Ру09 и Циан категория в интерфейсе совпадает с БД и выгрузкой. Отсутствующие реальные примеры явно перечислены в отчёте; соответствия дополнительно проверены на тестовых данных.',
    'Новое соответствие в общем JSON начинает работать после публикации без ручного изменения commercialCategory(). Неизвестные и земельные значения сохраняют оговорённое поведение.',
]:
    p(text, 'List Bullet')
p('Результат сдачи: изменения фронтенда и публикации, перечень проверенных объявлений со ссылками, краткий отчёт по критериям приёмки.')
for style in doc.styles:
    for border in list(style.element.iter(qn('w:pBdr'))):
        border.getparent().remove(border)
doc.styles['Subtitle'].font.color.rgb = RGBColor(0, 0, 0)
doc.save(ROOT / 'Frontend_categories_TZ.docx')
print(ROOT / 'Frontend_categories_TZ.docx')
