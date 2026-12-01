/*
 * Initiative hub: dashboard, filtros y mapa del formato nuevo de página de
 * iniciativa (templates/initiative/hub/).
 *
 * El servidor pinta todas las listas. Este script solo oculta lo que no pasa
 * los filtros, dibuja el mapa (Leaflet) y los gráficos (Chart.js) y muestra
 * el panel del país elegido. Sin JavaScript la página sigue completa.
 */
(function () {
  'use strict';

  var COLORS = { marker: '#5B7C99', hot: '#C2410C', accent: '#0066B8', navy: '#0A2540' };
  var TYPE_COLORS = { meeting: '#0A2540', training: '#B26A00', monitoring: '#0F7A3D', other: '#6B7785' };

  function all(root, selector) {
    return Array.prototype.slice.call(root.querySelectorAll(selector));
  }

  function fill(template, shown, total) {
    return (template || '').replace('{shown}', shown).replace('{total}', total);
  }

  function matches(element, state) {
    var type = element.getAttribute('data-type') || '';
    var countries = (element.getAttribute('data-countries') || '').split(' ');
    if (state.type && type !== state.type) { return false; }
    if (state.country && countries.indexOf(state.country) < 0) { return false; }
    return true;
  }

  function press(buttons, attribute, value) {
    buttons.forEach(function (button) {
      button.setAttribute('aria-pressed', button.getAttribute(attribute) === value ? 'true' : 'false');
    });
  }

  /* ---------- Filtros (portada y pestaña Activities) ---------- */
  function setupFilters(root) {
    var state = { country: '', type: '' };
    var listeners = [];
    var countryButtons = all(root, '[data-inh-country]');
    var typeButtons = all(root, '[data-inh-type]');
    var items = all(root, '[data-inh-activity]');
    var sites = all(root, '[data-inh-site]');
    var panels = all(root, '[data-inh-country-panel]');
    var counter = root.querySelector('[data-inh-count]');
    var none = root.querySelector('[data-inh-none]');
    var kpi = root.querySelector('[data-inh-kpi="activities"]');
    // Solo se cuentan las filas de la lista principal, no las del panel de país.
    var countable = items.filter(function (item) { return !item.closest('[data-inh-country-panel]'); });

    function apply() {
      var shown = 0;
      items.forEach(function (item) {
        // Dentro del panel de un país solo aplica el filtro de tipo.
        var inPanel = !!item.closest('[data-inh-country-panel]');
        var visible = inPanel ? (!state.type || item.getAttribute('data-type') === state.type) : matches(item, state);
        item.hidden = !visible;
        if (visible && !inPanel) { shown += 1; }
      });
      sites.forEach(function (site) {
        site.hidden = !!state.country && site.getAttribute('data-countries') !== state.country;
      });
      panels.forEach(function (panel) {
        panel.hidden = panel.getAttribute('data-inh-country-panel') !== state.country;
      });
      if (counter) { counter.textContent = fill(counter.getAttribute('data-template'), shown, countable.length); }
      if (none) { none.hidden = shown > 0 || countable.length === 0; }
      if (kpi) { kpi.textContent = shown; }
      press(countryButtons, 'data-inh-country', state.country);
      press(typeButtons, 'data-inh-type', state.type);
      listeners.forEach(function (listener) { listener(state); });
    }

    countryButtons.forEach(function (button) {
      button.addEventListener('click', function () {
        state.country = button.getAttribute('data-inh-country');
        apply();
      });
    });
    typeButtons.forEach(function (button) {
      button.addEventListener('click', function () {
        state.type = button.getAttribute('data-inh-type');
        apply();
      });
    });
    all(root, '[data-inh-country-pick]').forEach(function (button) {
      button.addEventListener('click', function () {
        state.country = button.getAttribute('data-inh-country-pick');
        apply();
      });
    });

    var api = {
      state: state,
      onChange: function (listener) { listeners.push(listener); },
      setCountry: function (slug) { state.country = slug; apply(); }
    };
    apply();
    return api;
  }

  /* ---------- Mapa ---------- */
  function setupMap(data, filters) {
    var holder = document.getElementById('inh-map');
    if (!holder || !window.L) { return; }
    var points = [];
    data.sites.forEach(function (site) {
      if (site.lat !== null && site.lon !== null) { points.push([site.lat, site.lon]); }
    });
    data.countries.forEach(function (country) {
      if (country.lat !== null && country.lon !== null) { points.push([country.lat, country.lon]); }
    });
    if (!points.length) { return; }
    holder.hidden = false;

    var map = L.map(holder, { scrollWheelZoom: false, worldCopyJump: true });
    var base = data.basemap || {};
    if (base.url) {
      L.tileLayer(base.url, { attribution: base.attribution || '', maxZoom: base.max_zoom || 16 }).addTo(map);
    }
    map.fitBounds(L.latLngBounds(points).pad(0.12));

    var countryMarkers = [];
    var largest = Math.max.apply(null, data.countries.map(function (c) { return c.count || 0; }).concat([1]));
    data.countries.forEach(function (country) {
      if (country.lat === null || country.lon === null) { return; }
      var marker = L.circleMarker([country.lat, country.lon], {
        radius: 10 + 14 * Math.sqrt((country.count || 0) / largest),
        color: COLORS.accent, weight: 2, fillColor: COLORS.accent, fillOpacity: 0.12
      }).addTo(map);
      marker.bindTooltip(country.title + ' · ' + (country.count || 0));
      marker.on('click', function () { filters.setCountry(country.slug); });
      countryMarkers.push({ slug: country.slug, marker: marker });
    });

    var siteMarkers = [];
    data.sites.forEach(function (site) {
      if (site.lat === null || site.lon === null) { return; }
      var marker;
      if (site.kind === 'venue') {
        marker = L.marker([site.lat, site.lon], {
          icon: L.divIcon({ className: 'inh-venue', iconSize: [12, 12] }), keyboard: false
        });
      } else {
        marker = L.circleMarker([site.lat, site.lon], {
          radius: 6, color: '#fff', weight: 1.5, fillColor: COLORS.marker, fillOpacity: 1
        });
      }
      marker.addTo(map);
      marker.bindTooltip(site.label || site.name);
      marker.on('click', function () { if (site.country) { filters.setCountry(site.country); } });
      siteMarkers.push({ site: site, marker: marker });
    });

    filters.onChange(function (state) {
      countryMarkers.forEach(function (entry) {
        var on = entry.slug === state.country;
        entry.marker.setStyle({ color: on ? COLORS.hot : COLORS.accent, fillColor: on ? COLORS.hot : COLORS.accent,
                                fillOpacity: on ? 0.22 : 0.12, weight: on ? 3 : 2 });
      });
      siteMarkers.forEach(function (entry) {
        var on = !!state.country && entry.site.country === state.country;
        if (entry.site.kind === 'venue') {
          var element = entry.marker.getElement();
          if (element) { element.classList.toggle('is-on', on); }
        } else {
          entry.marker.setStyle({ fillColor: on ? COLORS.hot : COLORS.marker });
        }
      });
    });
  }

  /* ---------- Gráficos ---------- */
  function setupCharts(data, filters) {
    var holder = document.querySelector('[data-inh-charts]');
    var byType = document.getElementById('inh-chart-type');
    var byYear = document.getElementById('inh-chart-year');
    if (!holder || !byType || !byYear || !window.Chart || !data.activities.length) { return; }
    holder.hidden = false;
    var labels = (data.labels && data.labels.types) || {};
    var options = {
      responsive: true, maintainAspectRatio: false,
      plugins: { legend: { display: false } },
      scales: { y: { beginAtZero: true, ticks: { precision: 0 } } }
    };
    var typeChart = new window.Chart(byType, { type: 'bar', data: { labels: [], datasets: [{ data: [] }] }, options: options });
    var yearChart = new window.Chart(byYear, { type: 'bar', data: { labels: [], datasets: [{ data: [] }] }, options: options });

    function draw(state) {
      var types = {};
      var years = {};
      data.activities.forEach(function (activity) {
        var inCountry = !state.country || (activity.countries || []).indexOf(state.country) >= 0;
        if (!inCountry) { return; }
        types[activity.activity_type] = (types[activity.activity_type] || 0) + 1;
        if ((!state.type || activity.activity_type === state.type) && activity.year) {
          years[activity.year] = (years[activity.year] || 0) + 1;
        }
      });
      var codes = Object.keys(types);
      typeChart.data.labels = codes.map(function (code) { return labels[code] || code; });
      typeChart.data.datasets[0].data = codes.map(function (code) { return types[code]; });
      typeChart.data.datasets[0].backgroundColor = codes.map(function (code) {
        return (!state.type || state.type === code) ? (TYPE_COLORS[code] || COLORS.navy) : '#C9D4DF';
      });
      typeChart.update();
      var sorted = Object.keys(years).sort();
      yearChart.data.labels = sorted;
      yearChart.data.datasets[0].data = sorted.map(function (year) { return years[year]; });
      yearChart.data.datasets[0].backgroundColor = COLORS.accent;
      yearChart.update();
    }
    filters.onChange(draw);
    draw(filters.state);
  }

  /* ---------- Publicaciones ---------- */
  function setupPublications(root) {
    var buttons = all(root, '[data-inh-area]');
    var items = all(root, '[data-inh-pub]');
    var counter = root.querySelector('[data-inh-pub-count]');
    if (!buttons.length) { return; }
    buttons.forEach(function (button) {
      button.addEventListener('click', function () {
        var area = button.getAttribute('data-inh-area');
        var shown = 0;
        items.forEach(function (item) {
          var visible = !area || (item.getAttribute('data-areas') || '').split('|').indexOf(area) >= 0;
          item.hidden = !visible;
          if (visible) { shown += 1; }
        });
        press(buttons, 'data-inh-area', area);
        if (counter) { counter.textContent = fill(counter.getAttribute('data-template'), shown, items.length); }
      });
    });
  }

  function start() {
    var data = null;
    var source = document.getElementById('inh-dashboard-data');
    if (source) {
      try { data = JSON.parse(source.textContent); } catch (error) { data = null; }
    }
    all(document, '[data-inh-filter-root]').forEach(function (root) {
      var filters = setupFilters(root);
      if (data && root.hasAttribute('data-inh-dashboard')) {
        setupMap(data, filters);
        setupCharts(data, filters);
      }
    });
    all(document, '[data-inh-pubs]').forEach(setupPublications);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', start);
  } else {
    start();
  }
})();
