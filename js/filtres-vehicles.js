window.createVehicleFilters = function ({ panel, onChange }) {
  if (!panel) throw new Error('No s’ha trobat el panell de filtres de vehicles.');
  if (typeof onChange !== 'function') throw new Error('Cal indicar la funció de canvi dels filtres.');

  const selected = {
    source: new Set(),
    route: new Set(),
    operador: new Set(),
    status: new Set(),
    alteracions: new Set()
  };
  let vehicles = [];
  let popup = null;
  let popupAnchor = null;

  function routeValue(vehicle) {
    const properties = vehicle.properties || vehicle;
    if (properties.operador === 'TRAM') {
      const shortName = String(properties.route_short_name || '').trim();
      if (/^T\d+$/i.test(shortName)) return shortName.toUpperCase();
      const routeId = String(properties.route_id || '').trim();
      return routeId ? `T${routeId.replace(/^T/i, '')}` : '';
    }
    return String(properties.route_id || properties.route_short_name || properties.route_long_name || '');
  }

  function routeLabel(vehicle) {
    const properties = vehicle.properties || vehicle;
    if (properties.operador === 'TRAM') return routeValue(vehicle);
    return [properties.route_short_name, properties.route_long_name]
      .filter(Boolean).join(' · ') || String(properties.route_id || properties.route_short_name || properties.route_long_name || '');
  }

  function uniqueOptions(vehicles, valueFn, labelFn = valueFn) {
    const options = new Map();
    vehicles.forEach(vehicle => {
      const value = String(valueFn(vehicle) || '').trim();
      if (!value) return;
      if (!options.has(value)) options.set(value, String(labelFn(vehicle) || value).trim());
    });
    return [...options].map(([value, label]) => ({ value, label }))
      .sort((a, b) => a.label.localeCompare(b.label));
  }

  function getOptions(key) {
    const candidates = vehicles.filter(vehicle => {
      const properties = vehicle.properties || vehicle;
      const route = routeValue(vehicle);
      return (key === 'source' || !selected.source.size || selected.source.has(String(properties.source || '')))
        && (key === 'route' || !selected.route.size || selected.route.has(route))
        && (key === 'operador' || !selected.operador.size || selected.operador.has(String(properties.operador || '')))
        && (key === 'status' || !selected.status.size || selected.status.has(String(properties.service_status || '')))
        && (key === 'alteracions' || !selected.alteracions.size || selected.alteracions.has(String(properties.alteracions || '')));
    });

    switch (key) {
      case 'source':
        return uniqueOptions(candidates, vehicle => vehicle.source);
      case 'route':
        return uniqueOptions(
          candidates,
          routeValue,
          routeLabel
        );
      case 'operador':
        return uniqueOptions(candidates, vehicle => vehicle.operador);
      case 'status':
        return uniqueOptions(
          candidates,
          vehicle => vehicle.service_status,
          vehicle => typeof window.localizedServiceStatus === 'function'
            ? window.localizedServiceStatus(vehicle.service_status)
            : vehicle.service_status
        );
      case 'alteracions':
        return uniqueOptions(
          candidates,
          vehicle => vehicle.alteracions,
          vehicle => vehicle.alteracions === 'active'
            ? t('activeAlterations')
            : vehicle.alteracions === 'none'
              ? t('noActiveAlterations')
              : vehicle.alteracions
        );
      default:
        throw new Error(`Filtre de vehicles desconegut: ${key}`);
    }
  }

  function filter(values) {
    return values.filter(vehicle => {
      const properties = vehicle.properties || vehicle;
      const route = routeValue(vehicle);
      return (!selected.source.size || selected.source.has(String(properties.source || '')))
        && (!selected.route.size || selected.route.has(route))
        && (!selected.operador.size || selected.operador.has(String(properties.operador || '')))
        && (!selected.status.size || selected.status.has(String(properties.service_status || '')))
        && (!selected.alteracions.size || selected.alteracions.has(String(properties.alteracions || '')));
    });
  }

  function closePopup() {
    if (popup) popup.style.display = 'none';
    popupAnchor = null;
  }

  function updateSummaries() {
    panel.querySelectorAll('.filtro-trigger[data-filter-key]').forEach(trigger => {
      const key = trigger.dataset.filterKey;
      const count = selected[key]?.size || 0;
      const summary = trigger.querySelector('.filtro-trigger-meta');
      if (summary) {
        summary.textContent = count ? t('filterSelected')(count) : t('filterAll_meta');
        summary.classList.toggle('active', count > 0);
      }
    });
  }

  function positionPopup() {
    if (!popup || !popupAnchor) return;
    const anchorRect = popupAnchor.getBoundingClientRect();
    const width = Math.max(180, Math.min(panel.clientWidth - 24, 320, window.innerWidth - 16));
    popup.style.width = `${width}px`;
    popup.style.left = `${Math.max(8, Math.min(anchorRect.left, window.innerWidth - width - 8))}px`;
    popup.style.top = `${Math.max(8, Math.min(anchorRect.bottom + 8, window.innerHeight - popup.offsetHeight - 8))}px`;
  }

  function openOptions(key, title, anchor) {
    popup.innerHTML = '';
    popup.dataset.key = key;
    popupAnchor = anchor;

    const header = document.createElement('div');
    header.className = 'filtro-popup-head';
    const heading = document.createElement('span');
    heading.textContent = title;
    const closeButton = document.createElement('button');
    closeButton.type = 'button';
    closeButton.className = 'filtro-popup-close';
    closeButton.setAttribute('aria-label', 'Tancar');
    closeButton.textContent = '×';
    closeButton.addEventListener('click', closePopup);
    header.append(heading, closeButton);

    const search = document.createElement('input');
    search.type = 'search';
    search.className = 'filtro-popup-search';
    search.placeholder = t('filterSearch')(title);
    search.autocomplete = 'off';

    const list = document.createElement('div');
    list.className = 'filtro-popup-list';
    const footer = document.createElement('div');
    footer.className = 'filtro-popup-footer';
    const clearButton = document.createElement('button');
    clearButton.type = 'button';
    clearButton.className = 'filtro-popup-clear';
    clearButton.textContent = t('filterClear');
    footer.appendChild(clearButton);
    popup.append(header, search, list, footer);

    function renderOptions(query = '') {
      list.innerHTML = '';
      const normalizedQuery = query.trim().toLocaleLowerCase();
      const options = getOptions(key).filter(option =>
        !normalizedQuery || option.label.toLocaleLowerCase().includes(normalizedQuery)
        || option.value.toLocaleLowerCase().includes(normalizedQuery)
      );
      if (!options.length) {
        const empty = document.createElement('div');
        empty.className = 'filtro-popup-empty';
        empty.textContent = t('filterEmpty');
        list.appendChild(empty);
        return;
      }
      options.forEach(option => {
        const item = document.createElement('label');
        item.className = 'filtro-popup-item';
        const checkbox = document.createElement('input');
        checkbox.type = 'checkbox';
        checkbox.checked = selected[key].has(option.value);
        const text = document.createElement('span');
        text.className = 'filtro-popup-item-text';
        text.textContent = option.label;
        checkbox.addEventListener('change', () => {
          if (checkbox.checked) selected[key].add(option.value);
          else selected[key].delete(option.value);
          updateSummaries();
          onChange();
        });
        item.append(checkbox, text);
        list.appendChild(item);
      });
    }

    clearButton.addEventListener('click', () => {
      selected[key].clear();
      renderOptions(search.value);
      updateSummaries();
      onChange();
    });
    search.addEventListener('input', () => renderOptions(search.value));
    renderOptions();
    popup.style.display = 'block';
    positionPopup();
  }

  function render() {
    closePopup();
    panel.innerHTML = '';
    const headerRow = document.createElement('div');
    headerRow.className = 'filtros-header';
    headerRow.innerHTML = `<div class="filtros-title"><span class="filtro-icon">⚙</span><span>${t('filtersTitle')}</span></div>`;
    const clearButton = document.createElement('button');
    clearButton.type = 'button';
    clearButton.className = 'clear-filters-btn';
    clearButton.textContent = t('clearSelectedFilters');
    clearButton.addEventListener('click', () => {
      Object.values(selected).forEach(values => values.clear());
      closePopup();
      updateSummaries();
      onChange();
    });
    headerRow.appendChild(clearButton);
    panel.appendChild(headerRow);

    const triggers = document.createElement('div');
    triggers.className = 'filtro-triggers';
    const groups = [
      ['source', t('filterSource')],
      ['route', t('filterRoute')],
      ['operador', t('filterOperator')],
      ['status', t('filterStatus')],
      ['alteracions', t('filterAlterations')]
    ];
    groups.forEach(([key, title]) => {
      const trigger = document.createElement('button');
      trigger.type = 'button';
      trigger.className = 'filtro-trigger';
      trigger.dataset.filterKey = key;
      trigger.innerHTML = `<span class="filtro-trigger-label"></span><span class="filtro-trigger-meta">${t('filterAll_meta')}</span>`;
      trigger.querySelector('.filtro-trigger-label').textContent = title;
      trigger.addEventListener('click', event => {
        event.stopPropagation();
        if (popup.dataset.key === key && popup.style.display === 'block') closePopup();
        else openOptions(key, title, trigger);
      });
      triggers.appendChild(trigger);
    });
    panel.appendChild(triggers);

    popup = document.createElement('div');
    popup.id = 'filtro-popup';
    popup.className = 'filtro-popup';
    popup.style.display = 'none';
    panel.appendChild(popup);
    updateSummaries();
  }

  function setVehicles(values) {
    vehicles = values.map(feature => feature.properties || feature);
    onChange();
  }

  document.addEventListener('click', event => {
    if (panel.contains(event.target)) return;
    closePopup();
  });
  window.addEventListener('resize', positionPopup);

  render();
  return {
    filter,
    render,
    setVehicles,
    hasActiveFilters() {
      return Object.values(selected).some(values => values.size > 0);
    },
    containsTarget(target) {
      const element = target instanceof Element ? target : target?.parentElement;
      return Boolean(element && panel.contains(element)
        && (popup?.contains(element) || element.closest('.filtro-trigger')));
    }
  };
};
