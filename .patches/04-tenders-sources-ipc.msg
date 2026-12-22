feat(tenders): window IPC for choosing sources (tenders:sources, tenders:setSources)

main.js: the window lists the registered sources (lib/tender-sources) with the profile choice and saves it;
tenders:search passes an explicit source list through. Preload and the «Тендеры» panel are in the same branch.

Tests: node --test test/tenders-sources-view.test.js test/tender-sources.test.js test/tenders*.test.js — 28 passed.
