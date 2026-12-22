'use strict';
// goszakupki.by — открывается только с белорусских IP. Конкурсы и «иные» процедуры — два раздела выдачи.
module.exports = {
  id: 'goszakupki',
  label: 'goszakupki.by',
  base: 'https://goszakupki.by',
  pageParam: 'page',
  tenderId(pathname) {
    const m = pathname.match(/^\/(tender|other|auction|marketing|request)\/(?:view|revision)\/(\d+)\/?$/i);
    return m ? `${m[1].toLowerCase()}-${m[2]}` : null;
  },
  searchUrls(keyword) {
    const q = encodeURIComponent(keyword);
    return [
      `https://goszakupki.by/tenders/posted?TendersSearch%5Btext%5D=${q}&per-page=50`,
      `https://goszakupki.by/other/posted?OtherSearch%5Btext%5D=${q}&TendersSearch%5Btext%5D=${q}&per-page=50`,
    ];
  },
};
