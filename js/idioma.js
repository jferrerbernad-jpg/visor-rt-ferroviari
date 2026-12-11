const TRANSLATIONS = {
  ca: {
    headerTitle: 'Visor vehicles en temps real',
    headerSubtitle: 'Oferta de Transport Públic de Catalunya',
    lastUpdateLabel: 'Última actualització',
    openFilters: 'Obrir filtres',
    languageSelector: "Selecció d'idioma",
    lastUpdate: 'Última actualització',
    noRealtime: 'Sense realtime',
    vehiclesCount: count => `${count} vehicle${count === 1 ? '' : 's'}`,
    filtersTitle: 'Filtres',
    clearSelectedFilters: 'Netejar filtres seleccionats',
    filterSource: 'Font de dades',
    filterRoute: 'Línia',
    filterOperator: 'Operador',
    filterStatus: 'Estat del servei',
    filterAlterations: 'Alteracions',
    filterShape: 'Shape',
    shapeYes: 'Sí',
    shapeNo: 'No',
    filterAll_meta: 'Tots',
    filterSelected: count => `${count} seleccionat${count === 1 ? '' : 's'}`,
    filterSearch: category => `Cerca ${category.toLowerCase()}…`,
    filterClear: 'Netejar',
    filterEmpty: 'Sense resultats',
    vehicle: 'Vehicle',
    line: 'Línia',
    operator: 'Operador',
    source: 'Font',
    destination: 'Destinació',
    nextStop: 'Proper parada',
    arrival: 'Arribada estimada',
    status: 'Estat del servei',
    alterations: 'Alteracions',
    activeAlterations: 'Incidències actives',
    noActiveAlterations: 'Sense incidències',
    noDelays: 'Sense incidències',
    delaysInService: 'Retards en el servei',
    alterationTitle: 'Alteració',
    description: 'Descripció',
    updated: 'Actualització'
  },
  es: {
    headerTitle: 'Visor de vehículos en tiempo real',
    headerSubtitle: 'Oferta de Transporte Público de Cataluña',
    lastUpdateLabel: 'Última actualización',
    openFilters: 'Abrir filtros',
    languageSelector: 'Selección de idioma',
    lastUpdate: 'Última actualización',
    noRealtime: 'Sin datos en tiempo real',
    vehiclesCount: count => `${count} vehículo${count === 1 ? '' : 's'}`,
    filtersTitle: 'Filtros',
    clearSelectedFilters: 'Limpiar filtros seleccionados',
    filterSource: 'Fuente de datos',
    filterRoute: 'Línea',
    filterOperator: 'Operador',
    filterStatus: 'Estado del servicio',
    filterAlterations: 'Alteraciones',
    filterShape: 'Shape',
    shapeYes: 'Sí',
    shapeNo: 'No',
    filterAll_meta: 'Todos',
    filterSelected: count => `${count} seleccionado${count === 1 ? '' : 's'}`,
    filterSearch: category => `Buscar ${category.toLowerCase()}…`,
    filterClear: 'Limpiar',
    filterEmpty: 'Sin resultados',
    vehicle: 'Vehículo',
    line: 'Línea',
    operator: 'Operador',
    source: 'Fuente',
    destination: 'Destino',
    nextStop: 'Próxima parada',
    arrival: 'Llegada estimada',
    status: 'Estado del servicio',
    alterations: 'Alteraciones',
    activeAlterations: 'Incidencias activas',
    noActiveAlterations: 'Sin incidencias',
    noDelays: 'Sin incidencias',
    delaysInService: 'Retrasos en el servicio',
    alterationTitle: 'Alteración',
    description: 'Descripción',
    updated: 'Actualización'
  },
  en: {
    headerTitle: 'Real-time vehicle viewer',
    headerSubtitle: 'Public Transport Services of Catalonia',
    lastUpdateLabel: 'Last update',
    openFilters: 'Open filters',
    languageSelector: 'Language selection',
    lastUpdate: 'Last update',
    noRealtime: 'No real-time data',
    vehiclesCount: count => `${count} vehicle${count === 1 ? '' : 's'}`,
    filtersTitle: 'Filters',
    clearSelectedFilters: 'Clear selected filters',
    filterSource: 'Data source',
    filterRoute: 'Route',
    filterOperator: 'Operator',
    filterStatus: 'Service status',
    filterAlterations: 'Alterations',
    filterShape: 'Route shape',
    shapeYes: 'Yes',
    shapeNo: 'No',
    filterAll_meta: 'All',
    filterSelected: count => `${count} selected`,
    filterSearch: category => `Search ${category.toLowerCase()}…`,
    filterClear: 'Clear',
    filterEmpty: 'No results',
    vehicle: 'Vehicle',
    line: 'Line',
    operator: 'Operator',
    source: 'Source',
    destination: 'Destination',
    nextStop: 'Next stop',
    arrival: 'Estimated arrival',
    status: 'Service status',
    alterations: 'Alterations',
    activeAlterations: 'Active incidents',
    noActiveAlterations: 'No active',
    noDelays: 'No incidents',
    delaysInService: 'Service delays',
    alterationTitle: 'Alteration',
    description: 'Description',
    updated: 'Updated'
  }
};

let UI_LANG = 'ca';
window.UI_LANG = UI_LANG;
Object.defineProperty(window, 'UI_LANG', {
  get() { return UI_LANG; },
  set(value) { UI_LANG = value; },
  configurable: true
});

const t = key => TRANSLATIONS[UI_LANG]?.[key] ?? TRANSLATIONS.ca[key] ?? key;

window.localizedServiceStatus = function localizedServiceStatus(status) {
  const value = String(status || '').trim();
  if (value === 'Sense incidències') return t('noDelays');
  if (value === 'Retards en el servei') return t('delaysInService');
  return status || '';
};

(function () {
  const LANGS = [
    { code: 'ca', label: 'CA' },
    { code: 'es', label: 'ES' },
    { code: 'en', label: 'EN' },
  ];

  function applyTranslations() {
    document.querySelectorAll('[data-i18n]').forEach(element => {
      element.textContent = t(element.dataset.i18n);
    });
    document.querySelectorAll('[data-i18n-aria]').forEach(element => {
      element.setAttribute('aria-label', t(element.dataset.i18nAria));
    });
  }

  function injectLangButtons() {
    const statusEl = document.querySelector('.header-status');
    if (!statusEl || statusEl.querySelector('.header-lang')) return;

    const wrap = document.createElement('div');
    wrap.className = 'header-lang';
    wrap.dataset.i18nAria = 'languageSelector';
    wrap.setAttribute('aria-label', t('languageSelector'));

    LANGS.forEach(({ code, label }) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'btn-lang' + (code === UI_LANG ? ' active' : '');
      btn.dataset.lang = code;
      btn.textContent = label;
      btn.setAttribute('aria-label', label);
      btn.addEventListener('click', () => setLang(code));
      wrap.appendChild(btn);
    });

    statusEl.appendChild(wrap);
  }

  function setLang(code) {
    if (!TRANSLATIONS[code] || code === UI_LANG) return;
    UI_LANG = code;
    document.documentElement.lang = code;
    applyTranslations();

    document.querySelectorAll('.btn-lang').forEach(btn => {
      btn.classList.toggle('active', btn.dataset.lang === code);
    });

    document.dispatchEvent(new CustomEvent('langchange', { detail: { lang: code } }));
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => {
      applyTranslations();
      injectLangButtons();
    });
  } else {
    applyTranslations();
    injectLangButtons();
  }

  window.langSwitcher = { setLang };
})();
