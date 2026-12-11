(function () {
  const root = document.getElementById('map-banner');
  let legendEntries = [];

  function closePanels() {
    root.querySelectorAll('.banner-panel').forEach(panel => panel.classList.remove('open'));
    root.querySelectorAll('.banner-btn').forEach(button => button.setAttribute('aria-expanded', 'false'));
  }

  function updateLegend(entries = legendEntries) {
    legendEntries = entries;
    const list = root.querySelector('.legend-items');
    if (!list) return;
    list.replaceChildren();

    if (!entries.length) {
      const empty = document.createElement('div');
      empty.className = 'legend-row legend-row-empty';
      empty.textContent = 'No hi ha vehicles disponibles';
      list.appendChild(empty);
      return;
    }

    const groups = new Map();
    entries.forEach(entry => {
      if (!groups.has(entry.operator)) groups.set(entry.operator, []);
      groups.get(entry.operator).push(entry);
    });

    groups.forEach((routes, operator) => {
      const group = document.createElement('section');
      group.className = 'legend-group';
      const heading = document.createElement('div');
      heading.className = 'legend-group-title';
      heading.textContent = operator;
      group.appendChild(heading);

      routes.forEach(({ label, color }) => {
        const row = document.createElement('div');
        row.className = 'legend-row';
        const swatch = document.createElement('span');
        swatch.className = 'legend-dot';
        swatch.style.backgroundColor = color;
        const name = document.createElement('span');
        name.className = 'legend-label';
        name.textContent = label;
        row.append(swatch, name);
        group.appendChild(row);
      });
      list.appendChild(group);
    });
  }

  function init() {
    root.querySelectorAll('.banner-btn').forEach(button => {
      button.addEventListener('click', event => {
        event.stopPropagation();
        const panel = root.querySelector(`#${button.getAttribute('aria-controls')}`);
        const opening = !panel.classList.contains('open');
        closePanels();
        if (opening) {
          panel.classList.add('open');
          button.setAttribute('aria-expanded', 'true');
        }
      });
    });

    root.querySelectorAll('input[name="basemap-mode"]').forEach(input => {
      input.addEventListener('change', () => window.onBasemapModeChange(input.value));
    });
    document.addEventListener('click', event => {
      if (!root.contains(event.target)) closePanels();
    });
    updateLegend();
  }

  window.banner = { init, updateLegend };
})();
