/* Shared Leaflet base map: Street (Carto) / Street (OSM) / Satellite, auto-fallback when tiles are blocked or offline.
   NOTE: OSM refuses tile requests without a Referer header, so we send the page origin (referrerPolicy). */
window.PPI = window.PPI || {};
PPI.baseMap = function (el, opts) {
  const rp = 'strict-origin-when-cross-origin';
  const layers = {
    'Street': L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {maxZoom: 19, referrerPolicy: rp, attribution: '© OpenStreetMap contributors'}),
    'Satellite': L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}', {maxZoom: 19, referrerPolicy: rp, attribution: 'Tiles © Esri'}),
    'Street (light)': L.tileLayer('https://{s}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}{r}.png', {subdomains: 'abcd', maxZoom: 19, referrerPolicy: rp, attribution: '© OpenStreetMap contributors © CARTO'})
  };
  const names = Object.keys(layers), map = L.map(el, opts);
  let cur = null; try { cur = localStorage.getItem('ppi.maplayer2'); } catch (e) {}
  if (!layers[cur]) cur = names[0];
  let active = layers[cur], errs = 0; const tried = {}; tried[cur] = 1;
  active.addTo(map);
  L.control.layers(layers, null, {position: 'topright'}).addTo(map);
  const note = document.createElement('div'); note.className = 'map-note'; note.style.display = 'none'; map.getContainer().appendChild(note);
  map.on('baselayerchange', e => { active = e.layer; errs = 0; tried[e.name] = 1; note.style.display = 'none'; try { localStorage.setItem('ppi.maplayer2', e.name); } catch (x) {} });
  names.forEach(n => layers[n].on('tileerror', () => {
    if (layers[n] !== active || ++errs < 4) return;
    errs = 0;
    const next = names.find(k => !tried[k]);
    if (next) { tried[next] = 1; map.removeLayer(active); active = layers[next]; active.addTo(map); note.textContent = 'Map background was blocked - switched to "' + next + '"'; }
    else note.textContent = 'Map background unavailable (no internet or blocked). Circle and points still work.';
    note.style.display = 'block';
  }));
  return map;
};
