const BASE_MAPS = {
  dark: 'https://api.maptiler.com/maps/019cd78e-b73a-7215-b550-59738d05b9d5/style.json?key=PWugjwqGJtkv1gAYBrrC',
  light: 'https://basemaps.cartocdn.com/gl/voyager-gl-style/style.json',
  satellite: {
      version: 8,
      sources: { osm: { type: 'raster', tiles: ['https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'], tileSize: 256 } },
      layers: [{ id: 'osm', type: 'raster', source: 'osm' }],
  }
};
const VEHICLES_SOURCE = 'vehicles';
const TRANSIT_SHAPES_SOURCE = 'transit-shapes';
const TRANSIT_SHAPES_LAYER = 'transit-shapes-line';
const TRANSIT_SHAPE_FILES = [
  {
    operator: 'FGC',
    shapesPath: '/shapes/fgc_shapes.json',
    routeCatalogPath: '/gtfs_tmob/routes.txt'
  },
  {
    operator: 'TMB',
    shapesPath: '/shapes/tmb_shapes.geojson',
    routeCatalogPath: '/gtfs_tmob/agen_TMB_/routes.txt',
    points: true
  },
  {
    operator: 'Rodalies',
    shapesPath: '/shapes/rod_shapes.json'
  },
  {
    operator: 'TRAM',
    shapesPath: '/shapes/tram_shapes_v2.geojson'
  }
];
const API_BASE_URL = window.location.origin;

// Colors forçats per línia (operador|línia). Posa aquí el color amb més contrast.
const COLOR_OVERRIDES = {
  'TMB|L5': '#4DA3FF',
  'TRAM|T1': '#00A99D',
  'TRAM|T2': '#00A99D',
  'TRAM|T3': '#00A99D',
  'TRAM|T4': '#00A99D',
  'TRAM|T5': '#00A99D',
  'TRAM|T6': '#00A99D',
  'FGC|L6': '#797FBC',
  'FGC|L7': '#B2600B',
  'FGC|L8': '#E274AA',
  'FGC|L12': '#B2AED3',
  'FGC|R5': '#3DBFC3',
  'FGC|R50': '#00738A',
  'FGC|R53': '#3DBFC3',
  'FGC|R6': '#B3B3B3',
  'FGC|R60': '#5B5B5B',
  'FGC|R63': '#B3B3B3',
  'FGC|RL1': '#FF8000',
  'FGC|FV': '#0A57A3'
};

// FGC: shapes que al fitxer no porten route_id
const FGC_SHAPE_ROUTES = {
  '100057': 'R63',
  '100058': 'R53'
};

function overrideColor(operator, label, color) {
  const line = String(label || '').trim().toUpperCase().split(' ')[0];
  const key = `${String(operator || '').trim().toUpperCase()}|${line}`;
  return COLOR_OVERRIDES[key] || color;
}

function normRouteId(value) {
  return String(value || '').trim().toUpperCase().replace(/^FGC_/, '');
}
const VEHICLE_LAYERS = ['vehicle-points'];
const map = new maplibregl.Map({
  container: 'map',
  style: BASE_MAPS.light,
  center: [2.0, 41.6],
  zoom: 8
});
const popup = new maplibregl.Popup({
  closeButton: true,
  closeOnClick: true,
  maxWidth: '280px',
  offset: 12
});
const latestTimeElement = document.querySelector('#header-last-update .value');
const realtimeElement = document.getElementById('header-realtime-status');
let vehicleFeatures = [];
let refreshInProgress = false;
let mapReady = false;
let lastRefreshTime = null;
let realtimeAvailable = false;
let hoveredVehicle = null;
let selectedVehicleId = null;
let transitShapesData = null;

map.addControl(new maplibregl.NavigationControl(), 'top-right');
map.addControl(new maplibregl.ScaleControl({ maxWidth: 150, unit: 'metric' }), 'bottom-left');
initGeocoder(map);

function formatDateTime(value) {
  const date = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(date.getTime())) return '—';
  return new Intl.DateTimeFormat(UI_LANG === 'ca' ? 'ca-ES' : UI_LANG, {
    timeZone: 'Europe/Madrid',
    dateStyle: 'short',
    timeStyle: 'medium'
  }).format(date);
}

function updateHeader(success, count, updatedAt = lastRefreshTime) {
  if (latestTimeElement) {
    latestTimeElement.textContent = updatedAt == null ? '—' : formatDateTime(updatedAt);
  }
  if (!realtimeElement) return;
  realtimeElement.textContent = success && count ? t('vehiclesCount')(count) : t('noRealtime');
  realtimeElement.classList.toggle('online', Boolean(success && count));
  realtimeElement.classList.toggle('offline', !(success && count));
}

function routeLabelImageId(color) {
  return `route-label-${String(color).replace(/^#/, '').toLowerCase()}`;
}

function crearFonsEtiqueta(mapInstance, color) {
  const id = routeLabelImageId(color);
  if (mapInstance.hasImage(id)) return id;

  const canvas = document.createElement('canvas');
  canvas.width = 60;
  canvas.height = 28;
  const context = canvas.getContext('2d');
  if (!context) throw new Error('No s’ha pogut crear el context del canvas de les etiquetes.');

  context.fillStyle = color;
  context.beginPath();
  context.roundRect(0, 0, canvas.width, canvas.height, 7);
  context.fill();
  mapInstance.addImage(id, context.getImageData(0, 0, canvas.width, canvas.height));
  return id;
}

function addVehicleLayers() {
  const sourceData = { type: 'FeatureCollection', features: [] };
  map.addSource(VEHICLES_SOURCE, {
    type: 'geojson',
    data: sourceData,
    generateId: true
  });
  addTransitShapesLayer();
  map.addLayer({
    id: 'vehicle-points',
    type: 'circle',
    source: VEHICLES_SOURCE,
    paint: {
      'circle-radius': 4.5,
      'circle-color': ['get', 'route_color'],
      'circle-stroke-color': '#000000',
      'circle-stroke-width': 0.5,
      'circle-opacity': 1
    }
  });
  ensureVehicleLayersTop();
  mapReady = true;
  updateVisibleVehicles();
}

function ensureVehicleLayersTop() {
  for (const layerId of VEHICLE_LAYERS) {
    if (map.getLayer(layerId)) {
      map.moveLayer(layerId);
    }
  }
}

function addTransitShapesLayer() {
  if (!transitShapesData || map.getSource(TRANSIT_SHAPES_SOURCE)) return;
  const labelColors = new Set(transitShapesData.features.map(feature =>
    feature.properties.route_color
  ));
  labelColors.forEach(color => crearFonsEtiqueta(map, color));
  map.addSource(TRANSIT_SHAPES_SOURCE, {
    type: 'geojson',
    data: transitShapesData
  });
  map.addLayer({
    id: TRANSIT_SHAPES_LAYER,
    type: 'line',
    source: TRANSIT_SHAPES_SOURCE,
    layout: {
      'line-cap': 'round',
      'line-join': 'round'
    },
    paint: {
      'line-color': ['get', 'route_color'],
      'line-width': 2,
      'line-opacity': 0.8
    }
  });
  map.addLayer({
    id: 'transit-shapes-labels',
    type: 'symbol',
    source: TRANSIT_SHAPES_SOURCE,
    minzoom: 13,

    layout: {
        'symbol-placement': 'line',
        'symbol-spacing': 600,

        // Fons de color
        'icon-image': ['get', 'label_bg'],
        'icon-text-fit': 'both',
        'icon-text-fit-padding': [2, 6, 2, 6],
        'icon-allow-overlap': false,

        // Text
        'text-field': ['get', 'route_label'],
        'text-font': ['Noto Sans Bold'],
        'text-size': 10,
        'text-padding': 3,
        'text-max-angle': 30,
        'text-keep-upright': true,
        'text-allow-overlap': false
    },
    paint: {
        'text-color': '#ffffff',
        'text-halo-width': 0
    }
  });
  updateTransitShapes(vehicleFilters.filter(vehicleFeatures));
  ensureVehicleLayersTop();
}

async function fetchShapeData(path) {
  const response = await fetch(path, { cache: 'no-store' });
  if (!response.ok) throw new Error(`Error carregant ${path}: HTTP ${response.status}`);
  return response.json();
}

async function fetchShapeText(path) {
  const response = await fetch(path, { cache: 'no-store' });
  if (!response.ok) throw new Error(`Error carregant ${path}: HTTP ${response.status}`);
  return response.text();
}

function routeIdFromShape(operator, properties) {
  if (properties.route_id) return String(properties.route_id).trim();
  const shapeId = String(properties.shape_id || '');
  if (operator === 'FGC') return FGC_SHAPE_ROUTES[shapeId] || '';
  if (operator === 'TMB') {
    const match = shapeId.match(/^TMB_1\.(\d+)\./i);
    return match ? `TMB_1.${match[1]}.1` : '';
  }
  if (operator === 'TRAM') {
    const match = shapeId.match(/^(TBS|TBX)_(\d+)$/i);
    if (!match) return '';
    const prefix = match[1].toUpperCase();
    const shapeNumber = Number(match[2]);
    const shapeRoutes = {
      TBX: {
        1: '2', 2: '2', 3: '2', 10: '2',
        4: '3', 5: '3', 11: '3', 12: '3', 13: '3', 14: '3',
        6: '1', 7: '1', 8: '1', 9: '1'
      },
      TBS: {
        1: '4', 2: '4',
        3: '5', 4: '5', 5: '5', 6: '5', 7: '5', 8: '5',
        9: '6', 10: '6'
      }
    };
    return shapeRoutes[prefix]?.[shapeNumber] || '';
  }
  return '';
}

function fallbackRouteLabel(operator, routeId) {
  if (operator === 'TMB') {
    const match = routeId.match(/^TMB_1\.(\d+)\.1$/i);
    return match ? match[1] : routeId;
  }
  if (operator === 'TRAM') return routeId ? `T${routeId}` : '';
  if (operator === 'Rodalies') {
    const match = routeId.match(/(R\d+[A-Z]?|RG\d|RL\d|RT\d)$/i);
    return match ? match[1].toUpperCase() : routeId;
  }
  return routeId;
}

function simplifyRouteLabel(operator, label) {
  if (operator === 'TMB') {
    const match = label.match(/^(L\d+)(S|N)$/i);
    if (match) return `${match[1].toUpperCase()} ${match[2].toUpperCase() === 'S' ? 'S' : 'N'}`;
  }
  return label;
}

function parseCsvRow(line) {
  const fields = [];
  let field = '';
  let quoted = false;
  for (let index = 0; index < line.length; index += 1) {
    const character = line[index];
    if (character === '"') {
      if (quoted && line[index + 1] === '"') {
        field += '"';
        index += 1;
      } else {
        quoted = !quoted;
      }
    } else if (character === ',' && !quoted) {
      fields.push(field);
      field = '';
    } else {
      field += character;
    }
  }
  fields.push(field);
  return fields;
}

function parseTmbRouteCatalog(csv) {
  const rows = csv.replace(/^\uFEFF/, '').split(/\r?\n/).filter(Boolean).map(parseCsvRow);
  const headers = rows.shift();
  const routeIdIndex = headers.indexOf('route_id');
  const routeNameIndex = headers.indexOf('route_short_name');
  const routeColorIndex = headers.indexOf('route_color');
  if (routeIdIndex < 0 || routeNameIndex < 0 || routeColorIndex < 0) {
    throw new Error('El catàleg de rutes TMB no conté route_id, route_short_name i route_color.');
  }
  return rows.map(fields => ({
    routeId: normRouteId(fields[routeIdIndex]),
    routeName: String(fields[routeNameIndex] || '').trim(),
    routeColor: String(fields[routeColorIndex] || '').trim().replace(/^#/, '')
  })).filter(route => route.routeId);
}

function pointShapesToLines(shapes, operator) {
  const pointsByShape = new Map();
  shapes.features.forEach(feature => {
    if (feature.geometry?.type !== 'Point' || !Array.isArray(feature.geometry.coordinates)) {
      throw new Error(`El fitxer de shapes ${operator} conté un punt GeoJSON invàlid.`);
    }
    const shapeId = String(feature.properties?.shape_id || '').trim();
    if (!shapeId) throw new Error(`Hi ha un shape sense shape_id al fitxer ${operator}.`);
    if (!pointsByShape.has(shapeId)) pointsByShape.set(shapeId, []);
    pointsByShape.get(shapeId).push(feature);
  });

  return [...pointsByShape.entries()].map(([shapeId, points]) => {
    points.sort((a, b) =>
      Number(a.properties.shape_pt_sequence) - Number(b.properties.shape_pt_sequence));
    return {
      type: 'Feature',
      geometry: {
        type: 'LineString',
        coordinates: points.map(point => point.geometry.coordinates)
      },
      properties: { shape_id: shapeId }
    };
  });
}

async function loadTransitShapes() {
  try {
    // Obtener vehículos desde la API para recuperar colores y nombres de línea.
    // Si la API todavía no tiene datos, las geometrías se cargarán igualmente.
    let vehicles = [];

    try {
      const response = await fetch(`${API_BASE_URL}/api/vehicles`, {
        cache: 'no-store'
      });

      if (response.ok) {
        const data = await response.json();

        if (Array.isArray(data)) {
          vehicles = data;
        }
      }
    } catch (error) {
      console.warn('No se han podido obtener los vehículos para completar las líneas.', error);
    }

    const operatorFeatures = await Promise.all(
      TRANSIT_SHAPE_FILES.map(async config => {
        const [shapes, routeCatalog] = await Promise.all([
          fetchShapeData(config.shapesPath),
          config.routeCatalogPath
            ? fetchShapeText(config.routeCatalogPath)
            : Promise.resolve('')
        ]);

        if (shapes?.type !== 'FeatureCollection' || !Array.isArray(shapes.features)) {
          throw new Error(
            `El fitxer de shapes ${config.operator} no és un GeoJSON FeatureCollection vàlid.`
          );
        }

        const operatorNames = config.operator === 'Rodalies'
          ? ['RODALIES', 'RENFE']
          : [config.operator.toUpperCase()];

        const operatorVehicles = vehicles.filter(vehicle =>
          operatorNames.includes(String(vehicle.operador || '').trim().toUpperCase())
        );

        const routeColors = new Map();
        const routeLabels = new Map();

        operatorVehicles.forEach(vehicle => {
          const routeId = normRouteId(vehicle.route_id);
          const color = String(vehicle.route_color || '').replace(/^#/, '');

          if (routeId && /^[0-9a-f]{6}$/i.test(color)) {
            routeColors.set(routeId, `#${color}`);
          }

          const label = String(
            vehicle.route_short_name || vehicle.route_id || ''
          ).trim();

          if (routeId && label) {
            routeLabels.set(routeId, label);
          }
        });

        if (routeCatalog) {
          parseTmbRouteCatalog(routeCatalog).forEach(route => {
            routeLabels.set(route.routeId, route.routeName);

            if (/^[0-9a-f]{6}$/i.test(route.routeColor)) {
              routeColors.set(route.routeId, `#${route.routeColor}`);
            }
          });
        }

        const features = config.points
          ? pointShapesToLines(shapes, config.operator)
          : shapes.features;

        return features
          .filter(feature => {
            if (config.operator !== 'TRAM') return true;

            const routeId = routeIdFromShape(
              config.operator,
              feature.properties || {}
            );

            return /^[1-6]$/.test(routeId);
          })
          .map(feature => {
            const properties = feature.properties || {};
            const routeId = routeIdFromShape(config.operator, properties);
            const shapeColor = String(properties.route_color || '').replace(/^#/, '');
            const routeKey = normRouteId(routeId);

            const routeColor = routeColors.get(routeKey)
              || (/^[0-9a-f]{6}$/i.test(shapeColor)
                ? `#${shapeColor}`
                : '#64748b');

            const routeLabel = routeLabels.get(routeKey)
              || fallbackRouteLabel(config.operator, routeId);

            const normalizedRouteLabel = config.operator === 'TRAM'
              && /^\d+$/.test(String(routeLabel || '').trim())
              ? `T${String(routeLabel).trim()}`
              : routeLabel;
            
            const finalColor = overrideColor(
              config.operator,
              normalizedRouteLabel,
              routeColor
            );

            return {
              ...feature,
              properties: {
                ...properties,
                operator: config.operator,
                route_id: routeId,
                route_label: simplifyRouteLabel(
                  config.operator,
                  normalizedRouteLabel
                ),
                label_bg: routeLabelImageId(finalColor),
                route_color: finalColor
              }
            };
          });
      })
    );

    transitShapesData = {
      type: 'FeatureCollection',
      features: operatorFeatures.flat()
    };

    if (mapReady) {
      addTransitShapesLayer();
    }

  } catch (error) {
    console.error(error);
  }
}

function updateVisibleVehicles() {
  const visibleVehicles = vehicleFilters.filter(vehicleFeatures);
  updateRouteLegend(visibleVehicles);
  updateTransitShapes(visibleVehicles);
  if (!mapReady || !map.getSource(VEHICLES_SOURCE)) return;
  const data = {
    type: 'FeatureCollection',
    features: visibleVehicles
  };
  map.getSource(VEHICLES_SOURCE).setData(data);
}

function updateTransitShapes(visibleVehicles) {
  const source = map.getSource(TRANSIT_SHAPES_SOURCE);
  if (!source || !transitShapesData) return;

  let features = transitShapesData.features;
  if (vehicleFilters.hasActiveFilters()) {
    const visibleRoutes = new Set(visibleVehicles.map(feature => {
      const properties = feature.properties || {};
      return `${String(properties.operador || '').trim().toUpperCase()}|${normRouteId(properties.route_id)}`;
    }));
    features = features.filter(feature => {
      const properties = feature.properties || {};
      const routeKey = `${String(properties.operator || '').trim().toUpperCase()}|${normRouteId(properties.route_id)}`;
      return visibleRoutes.has(routeKey);
    });
  }
  source.setData({ type: 'FeatureCollection', features });
}

function updateRouteLegend(visibleVehicles) {
  const routes = new Map();
  visibleVehicles.forEach(feature => {
    const vehicle = feature.properties;
    const rawOperator = String(vehicle.operador || '').trim();
    const operator = rawOperator.toUpperCase() === 'TMB' ? 'Metro' : rawOperator || 'Altres';
    const route = String(vehicle.route_short_name || vehicle.route_id || vehicle.operador || '—');
    const color = vehicle.route_color || '#64748b';
    routes.set(`${operator}|${route}|${color}`, { operator, label: route, color });
  });
  window.banner.updateLegend([...routes.values()]
    .sort((a, b) => a.operator.localeCompare(b.operator)
      || a.label.localeCompare(b.label, 'ca', { numeric: true, sensitivity: 'base' })));
}

function toVehicleFeatures(vehicles) {
  return vehicles.flatMap(vehicle => {
    const position = vehicle?.posicio;
    if (!position || position.lat == null || position.lon == null) return [];
    const latitude = Number(position.lat);
    const longitude = Number(position.lon);
    if (!Number.isFinite(latitude) || !Number.isFinite(longitude)) return [];
    const color = String(vehicle.route_color || '').replace(/^#/, '');
    return [{
      type: 'Feature',
      geometry: { type: 'Point', coordinates: [longitude, latitude] },
      properties: {
        ...vehicle,
          route_color: overrideColor(
          vehicle.operador,
          vehicle.route_short_name,
          /^[0-9a-f]{6}$/i.test(color) ? `#${color}` : '#64748b'
        )
      }
    }];
  });
}

function addPopupRow(container, label, value) {
  const row = document.createElement('div');
  row.className = 'popup-row';
  const heading = document.createElement('strong');
  heading.textContent = `${label}: `;
  row.append(heading, document.createTextNode(value == null || value === '' ? '—' : String(value)));
  container.appendChild(row);
}

function localizedVehicleText(vehicle, field) {
  const values = vehicle[`${field}_i18n`];
  if (values && typeof values === 'object') {
    return values[window.UI_LANG] || values.ca || values.es || values.en || '';
  }
  return vehicle[field] || '';
}

function createVehiclePopupContent(feature) {
  const vehicle = feature.properties || {};
  const content = document.createElement('div');
  const title = document.createElement('div');
  title.className = 'popup-nombre';
  title.textContent = `${vehicle.route_short_name || vehicle.route_id || t('vehicle')} · ${vehicle.vehicle_id || '—'}`;
  content.appendChild(title);

  addPopupRow(content, t('line'), vehicle.route_long_name || vehicle.route_id);
  addPopupRow(content, t('operator'), vehicle.operador);
  addPopupRow(content, t('source'), vehicle.source);
  addPopupRow(content, t('destination'), vehicle.destinacio);
  addPopupRow(content, t('nextStop'), vehicle.next_stop_name);
  const arrival = vehicle.estimated_arrival_time ?? vehicle.arrival_time;
  addPopupRow(content, t('arrival'), arrival == null ? '—' : `${arrival} min`);
  const status = vehicle.delay_minutes > 0
    ? `${typeof window.localizedServiceStatus === 'function'
      ? window.localizedServiceStatus(vehicle.service_status)
      : vehicle.service_status} (+${vehicle.delay_minutes} min)`
    : typeof window.localizedServiceStatus === 'function'
      ? window.localizedServiceStatus(vehicle.service_status)
      : vehicle.service_status;
  addPopupRow(content, t('status'), status);
  const alterationTitle = localizedVehicleText(vehicle, 'alteracio');
  const alterationDescription = localizedVehicleText(vehicle, 'descripcio');
  if (alterationTitle) {
    addPopupRow(content, t('alterationTitle'), alterationTitle);
  }
  if (alterationDescription) {
    addPopupRow(content, t('alterationTitle'), alterationDescription);
  }
  addPopupRow(content, t('updated'), vehicle.last_update ? formatDateTime(vehicle.last_update) : '—');
  return content;
}

function showVehiclePopup(feature) {
  const vehicle = feature.properties || {};
  selectedVehicleId = String(vehicle.vehicle_id || '');
  popup.setLngLat(feature.geometry.coordinates)
    .setDOMContent(createVehiclePopupContent(feature))
    .addTo(map);
}

popup.on('close', () => {
  selectedVehicleId = null;
});

async function refreshVehicles() {
  if (refreshInProgress) return;
  refreshInProgress = true;
  try {
    const response = await fetch(`${API_BASE_URL}/api/vehicles`, { cache: 'no-store' });
    if (!response.ok) throw new Error(`Error carregant vehicles: HTTP ${response.status}`);
    const vehicles = await response.json();
    if (!Array.isArray(vehicles)) throw new Error('La resposta de /api/vehicles no és una llista.');
    if (!vehicles.length) throw new Error('L’API no ha retornat vehicles.');

    vehicleFeatures = toVehicleFeatures(vehicles);
    vehicleFilters.setVehicles(vehicles);
    if (popup.isOpen() && selectedVehicleId) {
      const selectedFeature = vehicleFeatures.find(feature =>
        String(feature.properties.vehicle_id || '') === selectedVehicleId
      );
      if (selectedFeature) popup.setDOMContent(createVehiclePopupContent(selectedFeature));
    }
    const timestamps = vehicles
      .map(vehicle => Date.parse(vehicle.last_update || ''))
      .filter(Number.isFinite);
    lastRefreshTime = timestamps.length ? Math.max(...timestamps) : Date.now();
    realtimeAvailable = true;
    updateHeader(true, vehicleFeatures.length, lastRefreshTime);
  } catch (error) {
    console.error(error);
    realtimeAvailable = false;
    updateHeader(false, vehicleFeatures.length, lastRefreshTime);
  } finally {
    refreshInProgress = false;
  }
}

const vehicleFilters = window.createVehicleFilters({
  panel: document.getElementById('filtros-panel'),
  onChange: updateVisibleVehicles
});

map.on('load', () => {
  window.banner.init();
  addVehicleLayers();
  loadTransitShapes();
  refreshVehicles();
  window.setInterval(refreshVehicles, 30_000);
});

map.on('click', event => {
  if (!mapReady) return;
  const hits = map.queryRenderedFeatures(event.point, { layers: VEHICLE_LAYERS });
  const feature = hits[0];
  if (!feature) {
    popup.remove();
    return;
  }
  showVehiclePopup(feature);
});

map.on('mousemove', event => {
  const hits = mapReady
    ? map.queryRenderedFeatures(event.point, { layers: VEHICLE_LAYERS })
    : [];
  const feature = hits[0];
  const nextHover = feature?.id == null
    ? null
    : {
        source: feature.source,
        id: feature.id
      };

  if (hoveredVehicle && (
    !nextHover
    || hoveredVehicle.source !== nextHover.source
    || hoveredVehicle.id !== nextHover.id
  )) {
    map.setFeatureState(hoveredVehicle, { hover: false });
  }
  if (nextHover) map.setFeatureState(nextHover, { hover: true });
  hoveredVehicle = nextHover;
  map.getCanvas().style.cursor = feature ? 'pointer' : '';
});

map.on('mouseleave', () => {
  if (hoveredVehicle && map.getSource(hoveredVehicle.source)) {
    map.setFeatureState(hoveredVehicle, { hover: false });
  }
  hoveredVehicle = null;
  map.getCanvas().style.cursor = '';
});

window.onBasemapModeChange = value => {
  const style = BASE_MAPS[value];
  if (!style) {
    console.error(`Mapa base desconegut: ${value}`);
    return;
  }
  document.getElementById('map-wrap').classList.toggle('dark-map-controls', value === 'dark');
  if (hoveredVehicle && map.getSource(hoveredVehicle.source)) {
    map.setFeatureState(hoveredVehicle, { hover: false });
  }
  hoveredVehicle = null;
  mapReady = false;
  map.once('style.load', addVehicleLayers);
  map.setStyle(style);
};

const sidebar = document.getElementById('sidebar');
const overlay = document.getElementById('overlay');
document.getElementById('btn-menu').addEventListener('click', () => {
  sidebar.classList.toggle('open');
  overlay.classList.toggle('active');
});
overlay.addEventListener('click', () => {
  sidebar.classList.remove('open');
  overlay.classList.remove('active');
});

document.addEventListener('langchange', () => {
  vehicleFilters.render();
  updateVisibleVehicles();
  updateHeader(realtimeAvailable, vehicleFeatures.length, lastRefreshTime);
  if (popup.isOpen() && selectedVehicleId) {
    const selectedFeature = vehicleFeatures.find(feature =>
      String(feature.properties.vehicle_id || '') === selectedVehicleId
    );
    if (selectedFeature) {
      popup.setDOMContent(createVehiclePopupContent(selectedFeature));
    }
  }
});
