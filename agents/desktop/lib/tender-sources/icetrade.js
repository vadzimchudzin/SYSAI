'use strict';
// icetrade.by — открывается только с белорусских IP.
const TYPES = ['Trade', 'eTrade', 'socialOrder', 'singleSource', 'Auction', 'Request', 'contractingTrades', 'negotiations', 'Other'];

module.exports = {
  id: 'icetrade',
  label: 'icetrade.by',
  base: 'https://icetrade.by',
  pageParam: 'p',
  tenderId(pathname) {
    const m = pathname.match(/^\/tenders\/[\w-]+\/view\/(\d+)\/?$/i);
    return m ? m[1] : null;
  },
  searchUrls(keyword, { today }) {
    const q = encodeURIComponent(keyword);
    const types = TYPES.map((t) => `t%5B${t}%5D=1`).join('&');
    return [`https://icetrade.by/search/auctions?search_text=${q}&zakup_type%5B1%5D=1&zakup_type%5B2%5D=1&${types}` +
      `&request_end_from=${today}&sort=num%3Adesc&sbm=1&onPage=100`];
  },
  // Если фильтр «приём до» отсёк всё (площадка по-разному понимает дату), повторяем без него.
  relaxUrl(url) {
    return /request_end_from=/.test(url) ? url.replace(/&request_end_from=[^&]*/, '') : null;
  },
};
