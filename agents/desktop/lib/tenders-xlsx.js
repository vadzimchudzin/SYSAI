'use strict';
// В окне нет npm-зависимостей и не требуется установленный Excel.
// XLSX — ZIP с фиксированным набором частей OOXML. gzip даёт raw DEFLATE и CRC32
// и в Node 18, где zlib.crc32 ещё нет. Имена частей всегда ASCII.
const { gzipSync } = require('node:zlib');
const sources = require('./tender-sources');

function archive(parts) {
  const files = [], directory = [];
  let offset = 0;
  for (const [path, xml] of Object.entries(parts)) {
    const name = Buffer.from(path);
    const gzip = gzipSync(xml);
    const data = gzip.subarray(10, -8);
    const header = Buffer.alloc(30);
    header.writeUInt32LE(0x04034b50);
    header.writeUInt16LE(20, 4);
    header.writeUInt16LE(8, 8);
    header.writeUInt16LE(33, 12); // 1980-01-01
    header.writeUInt32LE(gzip.readUInt32LE(gzip.length - 8), 14);
    header.writeUInt32LE(data.length, 18);
    header.writeUInt32LE(gzip.readUInt32LE(gzip.length - 4), 22);
    header.writeUInt16LE(name.length, 26);
    const entry = Buffer.alloc(46);
    entry.writeUInt32LE(0x02014b50);
    entry.writeUInt16LE(20, 4);
    header.copy(entry, 6, 4);
    entry.writeUInt32LE(offset, 42);
    files.push(header, name, data);
    directory.push(entry, name);
    offset += header.length + name.length + data.length;
  }
  const central = Buffer.concat(directory);
  const end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50);
  end.writeUInt16LE(directory.length / 2, 8);
  end.writeUInt16LE(directory.length / 2, 10);
  end.writeUInt32LE(central.length, 12);
  end.writeUInt32LE(offset, 16);
  return Buffer.concat([...files, central, end]);
}

const ns = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main';
const rel = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships';
const pkg = 'http://schemas.openxmlformats.org/package/2006';
const mime = 'application/vnd.openxmlformats-officedocument.spreadsheetml';
const escape = (v) => String(v ?? '').replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\ufffe\uffff]/g, '')
  .replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const relationships = (links) => `<Relationships xmlns="${pkg}/relationships">${links.map(([type, target], i) =>
  `<Relationship Id="rId${i + 1}" Type="${rel}/${type}" Target="${escape(target)}"${type === 'hyperlink' ? ' TargetMode="External"' : ''}/>`).join('')}</Relationships>`;
// После обязательных none и gray125: заголовок, максимум, минимум, площадки, новая закупка.
const fills = ['1B2B44', 'FFE596', 'FFAAAA', 'D9EAFF', 'E9E3FF', 'CCF2E7'];
const formats = [
  [0,0,0], [1,2,0], [2,0,4], [2,0,164], [2,0,165], [2,0,0],
  [2,3,4], [2,4,4], [2,5,0], [2,6,0], [2,7,0],
];
// Свой цвет — у встроенных площадок; подключённые позже идут без заливки.
const highlight = { max: 6, min: 7, 'source:icetrade': 8, 'source:goszakupki': 9, fresh: 10 };
// Гиперссылка — только на карточку подключённой площадки, не на произвольный адрес из выдачи.
function sourceLink(value) {
  if (!/^https:\/\/\S+$/i.test(String(value || ''))) return false;
  let url;
  try { url = new URL(value); } catch { return false; }
  const host = url.host.replace(/^www\./, '').toLowerCase();
  return url.pathname.length > 1 && sources.all().some((s) => s.label.toLowerCase() === host);
}
const styles = `<styleSheet xmlns="${ns}">
<numFmts count="2"><numFmt numFmtId="164" formatCode="dd.mm.yyyy"/><numFmt numFmtId="165" formatCode="dd.mm.yyyy hh:mm"/></numFmts>
<fonts count="3"><font><sz val="11"/><name val="Calibri"/></font><font><b/><color rgb="FFFFFFFF"/><sz val="11"/></font><font><b/><sz val="11"/></font></fonts>
<fills count="${fills.length + 2}"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>
${fills.map(rgb => `<fill><patternFill patternType="solid"><fgColor rgb="FF${rgb}"/></patternFill></fill>`).join('')}</fills>
<borders count="1"><border/></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="${formats.length}">${formats.map(([font, fill, fmt]) =>
    `<xf xfId="0" fontId="${font}" fillId="${fill}" borderId="0" numFmtId="${fmt}" applyNumberFormat="1" applyAlignment="1" applyFont="1" applyFill="1"><alignment vertical="center" wrapText="1"/></xf>`).join('')}</cellXfs>
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>`;

function sheet(widths, rows, links = [], items = [], totals = null) {
  const hyperlinks = [];
  const body = rows.map((row, i) => {
    const item = items[i - 1];
    const group = totals?.get(row[3]);
    const cells = row.map((value, j) => {
      const ref = String.fromCharCode(65 + j) + (i + 1);
      let style = i ? 0 : 1;
      if (i && j === 2 && Number.isFinite(value)) {
        style = 2;
        // Сравниваем только внутри валюты выгрузки. При одной цене нет разных крайних значений.
        if (group && group.max > group.min) {
          if (value === group.max) style = highlight.max;
          if (value === group.min) style = highlight.min;
        }
      }
      if (j === 5 && highlight[`source:${item?.source}`]) style = highlight[`source:${item.source}`];
      if (j === 8 && item?.fresh) style = highlight.fresh;
      if (i && j === 1 && /^\d{4}-\d\d-\d\d(T\d\d:\d\d)?$/.test(value)) {
        // Excel хранит местное время как доли суток, без сдвига на зону ПК.
        const ms = Date.parse(value.slice(0, 10) + (value.slice(10) || 'T00:00') + 'Z');
        if (Number.isFinite(ms)) { style = value.length > 10 ? 4 : 3; value = ms / 86400000 + 25569; }
      }
      if (i && j === 0) style = 5;
      if (j >= 10 && sourceLink(value)) {
        links.push(['hyperlink', value]);
        hyperlinks.push(`<hyperlink ref="${ref}" r:id="rId${links.length}"/>`);
      }
      // Текст площадки всегда inlineStr, в том числе строки, начинающиеся с "=".
      return Number.isFinite(value) ? `<c r="${ref}" s="${style}"><v>${value}</v></c>`
        : `<c r="${ref}" s="${style}" t="inlineStr"><is><t>${escape(value)}</t></is></c>`;
    });
    return `<row r="${i + 1}"${i ? '' : ' ht="32" customHeight="1"'}>${cells.join('')}</row>`;
  });
  const cols = widths.map((w, i) => `<col min="${i+1}" max="${i+1}" width="${w}" customWidth="1"/>`);
  return `<worksheet xmlns="${ns}" xmlns:r="${rel}"><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>
<cols>${cols.join('')}</cols><sheetData>${body.join('')}</sheetData>
<autoFilter ref="A1:${String.fromCharCode(64 + widths.length)}${rows.length}"/>
${hyperlinks.length ? '<hyperlinks>' + hyperlinks.join('') + '</hyperlinks>' : ''}</worksheet>`;
}

function toExcel(items, info = {}) {
  const totals = new Map();
  const data = [['Предмет закупки', 'Подать до (Минск)', 'Сумма', 'Валюта', 'Заказчик', 'Площадка', 'Номер', 'Статус', 'Новый', 'Ключевые слова', 'Ссылка', 'Также на']];
  let fresh = 0, unpriced = 0;
  for (const it of items) {
    const amount = it.price?.amount, currency = it.price?.currency || '';
    if (it.fresh) fresh++;
    if (Number.isFinite(amount)) {
      const group = totals.get(currency) || { count: 0, cents: 0, min: amount, max: amount };
      group.min = Math.min(group.min, amount);
      group.max = Math.max(group.max, amount);
      group.count++; group.cents += Math.round(amount * 100);
      totals.set(currency, group);
    } else unpriced++;
    data.push([it.title, it.deadline?.iso || it.deadline?.text, amount, currency, it.customer, it.label || (it.source + '.by'),
      it.number || it.id, it.status, it.fresh ? 'Да' : 'Нет', it.keywords?.join(', '), it.url, it.also?.map(a => a.url).join('\n')]);
  }
  const summary = [['В выгрузке', 'Количество', 'Сумма'], ['Тендеры', items.length], ['Новые', fresh], ['Без цены', unpriced],
    ...Array.from(totals, ([c, g]) => [c || 'Валюта не указана', g.count, g.cents / 100])];
  if (Number.isFinite(info.total)) summary.push(['До фильтрации', info.total]);
  if (info.at) summary.push(['Поиск (Минск)', new Date(info.at).toLocaleString('ru-RU', { timeZone: 'Europe/Minsk' })]);
  if (info.partial) summary.push(['Неполная выдача', 'Да']);
  if (info.previous) summary.push(['Предыдущая выдача', 'Да']);
  const links = [];
  const table = sheet([50, 25, 22, 14, 38, 21, 23, 25, 13, 32, 45, 45], data, links, items, totals);
  const parts = {
    '[Content_Types].xml': `<Types xmlns="${pkg}/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/xl/workbook.xml" ContentType="${mime}.sheet.main+xml"/><Override PartName="/xl/styles.xml" ContentType="${mime}.styles+xml"/>
<Override PartName="/xl/worksheets/sheet1.xml" ContentType="${mime}.worksheet+xml"/><Override PartName="/xl/worksheets/sheet2.xml" ContentType="${mime}.worksheet+xml"/></Types>`,
    '_rels/.rels': relationships([['officeDocument', 'xl/workbook.xml']]),
    'xl/workbook.xml': `<workbook xmlns="${ns}" xmlns:r="${rel}"><sheets><sheet name="Тендеры" sheetId="1" r:id="rId1"/><sheet name="Сводка" sheetId="2" r:id="rId2"/></sheets></workbook>`,
    'xl/_rels/workbook.xml.rels': relationships([['worksheet', 'worksheets/sheet1.xml'], ['worksheet', 'worksheets/sheet2.xml'], ['styles', 'styles.xml']]),
    'xl/styles.xml': styles, 'xl/worksheets/sheet1.xml': table, 'xl/worksheets/sheet2.xml': sheet([32, 19, 25], summary),
  };
  if (links.length) parts['xl/worksheets/_rels/sheet1.xml.rels'] = relationships(links);
  return archive(parts);
}

module.exports = { toExcel };
