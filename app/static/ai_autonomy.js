(() => {
  'use strict';
  document.querySelectorAll('.autonomy-form input[data-output]').forEach(input => {
    const output = document.getElementById(input.dataset.output);
    if (output) input.addEventListener('input', () => { output.textContent = input.value; });
  });
  const search = document.getElementById('autonomy-person-search');
  if (!search) return;
  const people = [...document.querySelectorAll('.autonomy-person')];
  const count = document.getElementById('autonomy-person-count');
  const empty = document.getElementById('autonomy-search-empty');
  search.addEventListener('input', () => {
    const query = search.value.trim().toLocaleLowerCase('ru');
    let visible = 0;
    people.forEach(person => {
      const match = (person.dataset.personName || '').toLocaleLowerCase('ru').includes(query);
      person.hidden = !match;
      if (match) visible += 1;
    });
    if (count) count.textContent = `Показано: ${visible} из ${people.length}`;
    if (empty) empty.hidden = visible !== 0;
  });
})();
