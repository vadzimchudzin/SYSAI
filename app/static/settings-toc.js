// Settings: the section bar on top shows which group is on screen now.
(function () {
  const bar = document.querySelector('.settings-toc');
  if (!bar || !('IntersectionObserver' in window)) return;
  const links = new Map([...bar.querySelectorAll('a[href^="#"]')].map(a => [a.getAttribute('href').slice(1), a]));
  const mark = id => links.forEach((a, key) => a.classList.toggle('on', key === id));
  const seen = new Map();
  const watch = new IntersectionObserver(entries => {
    entries.forEach(e => seen.set(e.target.id, e.isIntersecting ? e.boundingClientRect.top : null));
    const visible = [...seen].filter(([, top]) => top !== null).sort((x, y) => x[1] - y[1]);
    if (visible.length) mark(visible[0][0]);
  }, { rootMargin: '-80px 0px -55% 0px' });
  links.forEach((_, id) => { const el = document.getElementById(id); if (el) watch.observe(el); });
  // at the very bottom the last group may be too short to reach the top: mark it anyway
  const last = [...links.keys()].pop();
  const bottom = () => { const d = document.scrollingElement; if (d && d.scrollTop > 0 && d.scrollTop + innerHeight >= d.scrollHeight - 4) mark(last); };
  addEventListener('scroll', bottom, { passive: true });
  addEventListener('load', bottom);
})();
