(function() {
  'use strict';

  var LOCATIONS_URL = '/static/data/turkey_locations.json';
  var locationsPromise = null;
  var neighborhoodsCache = Object.create(null);

  function t(msg) {
    if (window.BiteFlowI18n && typeof window.BiteFlowI18n.tr === 'function') {
      return window.BiteFlowI18n.tr(msg);
    }
    return msg;
  }

  function normTR(str) {
    if (!str) return '';
    return String(str)
      .replace(/İ/g, 'i')
      .replace(/I/g, 'i')
      .replace(/ı/g, 'i')
      .replace(/Ç/g, 'c')
      .replace(/ç/g, 'c')
      .replace(/Ş/g, 's')
      .replace(/ş/g, 's')
      .replace(/Ğ/g, 'g')
      .replace(/ğ/g, 'g')
      .replace(/Ö/g, 'o')
      .replace(/ö/g, 'o')
      .replace(/Ü/g, 'u')
      .replace(/ü/g, 'u')
      .toLowerCase()
      .trim();
  }

  function loadLocations() {
    if (!locationsPromise) {
      locationsPromise = fetch(LOCATIONS_URL)
        .then(function(r) { return r.ok ? r.json() : []; })
        .catch(function() { return []; });
    }
    return locationsPromise;
  }

  function loadNeighborhoods(districtId) {
    if (!districtId) return Promise.resolve([]);
    if (neighborhoodsCache[districtId]) {
      return Promise.resolve(neighborhoodsCache[districtId]);
    }
    return fetch('/api/geo/neighborhoods?district_id=' + encodeURIComponent(districtId))
      .then(function(r) { return r.ok ? r.json() : []; })
      .then(function(list) {
        var clean = Array.isArray(list) ? list : [];
        neighborhoodsCache[districtId] = clean;
        return clean;
      })
      .catch(function() { return []; });
  }

  function escapeHtml(text) {
    return String(text)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function rankMatches(items, query, getLabel) {
    var q = normTR(query);
    if (!q) return items.slice(0, 81);
    var prefix = [];
    var mid = [];
    for (var i = 0; i < items.length; i++) {
      var item = items[i];
      var lbl = normTR(getLabel(item));
      if (lbl.indexOf(q) === 0) {
        prefix.push(item);
      } else if (lbl.indexOf(q) !== -1) {
        mid.push(item);
      }
    }
    return prefix.concat(mid);
  }

  function highlightMatch(label, query) {
    var q = normTR(query);
    if (!q) return escapeHtml(label);
    var normLbl = normTR(label);
    var idx = normLbl.indexOf(q);
    if (idx === -1) return escapeHtml(label);
    return (
      escapeHtml(label.slice(0, idx)) +
      '<mark>' +
      escapeHtml(label.slice(idx, idx + q.length)) +
      '</mark>' +
      escapeHtml(label.slice(idx + q.length))
    );
  }

  function attachAutocomplete(input, options) {
    if (!input) return null;
    input.setAttribute('autocomplete', 'off');

    var wrap = document.createElement('div');
    wrap.className = 'ac-wrap';
    input.parentNode.insertBefore(wrap, input);
    wrap.appendChild(input);

    var menu = document.createElement('div');
    menu.className = 'ac-menu';
    menu.setAttribute('role', 'listbox');
    menu.hidden = true;
    wrap.appendChild(menu);

    var activeIdx = -1;
    var currentItems = [];

    function closeMenu() {
      menu.hidden = true;
      activeIdx = -1;
    }

    function renderMenu(query) {
      var all = options.getItems();
      currentItems = rankMatches(all, query, options.getLabel).slice(0, 60);
      activeIdx = -1;
      if (!currentItems.length) {
        if (options.emptyMessage) {
          menu.innerHTML = '<div class="ac-empty">' + escapeHtml(t(options.emptyMessage)) + '</div>';
          menu.hidden = false;
        } else {
          closeMenu();
        }
        return;
      }
      menu.innerHTML = currentItems
        .map(function(item, idx) {
          var lbl = options.getLabel(item);
          var sub = options.getMeta ? options.getMeta(item) : '';
          return (
            '<div class="ac-item" role="option" data-idx="' + idx + '">' +
              '<span>' + highlightMatch(lbl, query) + '</span>' +
              (sub ? '<span class="ac-meta">' + escapeHtml(sub) + '</span>' : '') +
            '</div>'
          );
        })
        .join('');
      menu.hidden = false;
    }

    function selectItem(idx) {
      if (idx < 0 || idx >= currentItems.length) return;
      var item = currentItems[idx];
      input.value = options.getLabel(item);
      closeMenu();
      if (options.onSelect) options.onSelect(item);
    }

    function setActive(next) {
      var nodes = menu.querySelectorAll('.ac-item');
      if (!nodes.length) return;
      if (next < 0) next = nodes.length - 1;
      if (next >= nodes.length) next = 0;
      for (var i = 0; i < nodes.length; i++) {
        nodes[i].classList.toggle('active', i === next);
      }
      activeIdx = next;
      if (nodes[activeIdx]) {
        nodes[activeIdx].scrollIntoView({ block: 'nearest' });
      }
    }

    input.addEventListener('focus', function() {
      if (options.onFocus) options.onFocus();
      renderMenu(input.value);
    });
    input.addEventListener('input', function() {
      renderMenu(input.value);
    });
    input.addEventListener('keydown', function(e) {
      if (menu.hidden) {
        if (e.key === 'ArrowDown') {
          renderMenu(input.value);
          e.preventDefault();
        }
        return;
      }
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        setActive(activeIdx + 1);
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        setActive(activeIdx - 1);
      } else if (e.key === 'Enter' && activeIdx >= 0) {
        e.preventDefault();
        selectItem(activeIdx);
      } else if (e.key === 'Escape') {
        closeMenu();
      }
    });

    menu.addEventListener('mousedown', function(e) {
      var el = e.target.closest('.ac-item[data-idx]');
      if (!el) return;
      e.preventDefault();
      selectItem(parseInt(el.getAttribute('data-idx'), 10));
    });

    document.addEventListener('click', function(e) {
      if (!wrap.contains(e.target)) closeMenu();
    });

    return {
      close: closeMenu,
      refresh: function() {
        if (document.activeElement === input) {
          renderMenu(input.value);
        }
      }
    };
  }

  function attachStreetAutocomplete(streetInput, getContext, onPick) {
    if (!streetInput) return;
    streetInput.setAttribute('autocomplete', 'off');

    var wrap = document.createElement('div');
    wrap.className = 'ac-wrap';
    streetInput.parentNode.insertBefore(wrap, streetInput);
    wrap.appendChild(streetInput);

    var menu = document.createElement('div');
    menu.className = 'ac-menu';
    menu.setAttribute('role', 'listbox');
    menu.hidden = true;
    wrap.appendChild(menu);

    var timer = null;
    var items = [];
    var activeIdx = -1;

    function closeMenu() {
      menu.hidden = true;
      activeIdx = -1;
    }

    function setActive(next) {
      var nodes = menu.querySelectorAll('.ac-item[data-stidx]');
      if (!nodes.length) return;
      if (next < 0) next = nodes.length - 1;
      if (next >= nodes.length) next = 0;
      for (var i = 0; i < nodes.length; i++) {
        nodes[i].classList.toggle('active', i === next);
      }
      activeIdx = next;
    }

    function pick(idx) {
      var item = items[idx];
      if (!item) return;
      closeMenu();
      onPick(item);
    }

    streetInput.addEventListener('input', function() {
      var q = streetInput.value.trim();
      clearTimeout(timer);
      if (q.length < 3) {
        closeMenu();
        return;
      }
      timer = setTimeout(function() {
        var ctx = getContext();
        var url =
          '/api/geo/search?q=' + encodeURIComponent(q) +
          '&province=' + encodeURIComponent(ctx.province || '') +
          '&district=' + encodeURIComponent(ctx.district || '');
        fetch(url)
          .then(function(r) { return r.ok ? r.json() : []; })
          .then(function(res) {
            items = Array.isArray(res) ? res : [];
            activeIdx = -1;
            if (!items.length) {
              closeMenu();
              return;
            }
            menu.innerHTML = items
              .map(function(item, idx) {
                var main = item.street || item.neighborhood || item.display_name.split(',')[0];
                var meta = [item.neighborhood, item.district].filter(Boolean).join(', ');
                return (
                  '<div class="ac-item" role="option" data-stidx="' + idx + '">' +
                    '<span>' + escapeHtml(main) + '</span>' +
                    (meta ? '<span class="ac-meta">' + escapeHtml(meta) + '</span>' : '') +
                  '</div>'
                );
              })
              .join('');
            menu.hidden = false;
          })
          .catch(function() { closeMenu(); });
      }, 350);
    });

    streetInput.addEventListener('keydown', function(e) {
      if (menu.hidden) return;
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        setActive(activeIdx + 1);
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        setActive(activeIdx - 1);
      } else if (e.key === 'Enter' && activeIdx >= 0) {
        e.preventDefault();
        pick(activeIdx);
      } else if (e.key === 'Escape') {
        closeMenu();
      }
    });

    menu.addEventListener('mousedown', function(e) {
      var el = e.target.closest('.ac-item[data-stidx]');
      if (!el) return;
      e.preventDefault();
      pick(parseInt(el.getAttribute('data-stidx'), 10));
    });

    document.addEventListener('click', function(e) {
      if (!wrap.contains(e.target)) closeMenu();
    });
  }

  function initAddressPicker(box) {
    if (!box || box.dataset.pickerBound === '1') return;
    box.dataset.pickerBound = '1';

    var provInput = box.querySelector('input[name="province"]');
    var distInput = box.querySelector('input[name="district"]');
    var subInput = box.querySelector('input[name="subdistrict"]');
    var neighInput = box.querySelector('input[name="neighborhood"]');
    var streetInput = box.querySelector('input[name="street"]');
    var latInput = box.querySelector('input[name="latitude"]');
    var lonInput = box.querySelector('input[name="longitude"]');
    var mapCanvas = box.querySelector('.address-map-canvas');
    var searchInput = box.querySelector('.geo-search-input');
    var searchMenu = box.querySelector('.geo-search-menu');
    var locateBtn = box.querySelector('.geo-locate-btn');
    var layerBtn = box.querySelector('.geo-layer-btn');
    var coordPill = box.querySelector('.geo-coord-pill');
    var statusEl = box.querySelector('.geo-status-note');

    var initLat = parseFloat(box.getAttribute('data-init-lat') || (latInput && latInput.value) || '39.900000');
    var initLon = parseFloat(box.getAttribute('data-init-lon') || (lonInput && lonInput.value) || '32.850000');
    if (isNaN(initLat)) initLat = 39.9;
    if (isNaN(initLon)) initLon = 32.85;

    var provinces = [];
    var selectedProvince = null;
    var selectedDistrict = null;
    var currentNeighborhoods = [];
    var loadedDistrictId = null;

    var map = null;
    var marker = null;
    var mapInitDone = false;
    var isSatellite = false;
    var activeTileGroup = null;
    var themeObserver = null;

    var subController = null;
    var neighController = null;

    function updateCoords(lat, lon) {
      var latStr = Number(lat).toFixed(6);
      var lonStr = Number(lon).toFixed(6);
      if (latInput) latInput.value = latStr;
      if (lonInput) lonInput.value = lonStr;
      if (coordPill) coordPill.textContent = latStr + ', ' + lonStr;
    }

    function setStatus(msg) {
      if (statusEl) statusEl.textContent = msg ? t(msg) : '';
    }

    function findProvinceObj(name) {
      var target = normTR(name);
      if (!target) return null;
      for (var i = 0; i < provinces.length; i++) {
        if (normTR(provinces[i].name) === target) return provinces[i];
      }
      return null;
    }

    function findDistrictObj(provObj, distName) {
      if (!provObj || !Array.isArray(provObj.districts)) return null;
      var target = normTR(distName);
      if (!target) return null;
      for (var i = 0; i < provObj.districts.length; i++) {
        if (normTR(provObj.districts[i].name) === target) return provObj.districts[i];
      }
      return null;
    }

    function ensureNeighborhoodsLoaded() {
      var provObj = selectedProvince || findProvinceObj(provInput ? provInput.value : '');
      var distObj = selectedDistrict || findDistrictObj(provObj, distInput ? distInput.value : '');
      if (!distObj || !distObj.id) return Promise.resolve([]);
      if (loadedDistrictId === distObj.id && currentNeighborhoods.length) {
        return Promise.resolve(currentNeighborhoods);
      }
      return loadNeighborhoods(distObj.id).then(function(list) {
        currentNeighborhoods = list;
        loadedDistrictId = distObj.id;
        if (subController) subController.refresh();
        if (neighController) neighController.refresh();
        return list;
      });
    }

    function applyGeoPayload(data, overwriteAll) {
      if (!data) return;
      if (data.province && provInput && (overwriteAll || !provInput.value.trim() || data.province !== provInput.value)) {
        var matched = findProvinceObj(data.province);
        provInput.value = matched ? matched.name : data.province;
        selectedProvince = matched;
      }
      if (data.district && distInput) {
        var dMatched = findDistrictObj(selectedProvince, data.district);
        distInput.value = dMatched ? dMatched.name : data.district;
        selectedDistrict = dMatched;
        if (dMatched) ensureNeighborhoodsLoaded();
      }
      if (subInput && (data.subdistrict || data.district)) {
        subInput.value = data.subdistrict || data.district;
      }
      if (neighInput && data.neighborhood) neighInput.value = data.neighborhood;
      if (streetInput && data.street) streetInput.value = data.street;
    }

    function buildBaseLayer() {
      var isDark = document.documentElement.getAttribute('data-theme') === 'dark';
      if (isSatellite) {
        var imagery = window.L.tileLayer(
          'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
          { maxNativeZoom: 18, maxZoom: 19, attribution: 'Tiles &copy; Esri' }
        );
        var labels = window.L.tileLayer(
          'https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}',
          { maxNativeZoom: 18, maxZoom: 19, attribution: '&copy; Esri' }
        );
        return window.L.layerGroup([imagery, labels]);
      }
      if (isDark) {
        var darkBase = window.L.tileLayer(
          'https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}',
          { maxNativeZoom: 16, maxZoom: 19, attribution: 'Tiles &copy; Esri' }
        );
        var darkRef = window.L.tileLayer(
          'https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Reference/MapServer/tile/{z}/{y}/{x}',
          { maxNativeZoom: 16, maxZoom: 19, attribution: '&copy; Esri' }
        );
        return window.L.layerGroup([darkBase, darkRef]);
      }
      return window.L.tileLayer(
        'https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}',
        { maxNativeZoom: 18, maxZoom: 19, attribution: 'Tiles &copy; Esri' }
      );
    }

    function syncTileLayer() {
      if (!map) return;
      if (activeTileGroup) {
        map.removeLayer(activeTileGroup);
      }
      activeTileGroup = buildBaseLayer();
      activeTileGroup.addTo(map);
      if (layerBtn) {
        layerBtn.textContent = t(isSatellite ? 'Map View' : 'Satellite');
        layerBtn.classList.toggle('active', isSatellite);
      }
    }

    function movePin(lat, lon, zoom, shouldReverse) {
      updateCoords(lat, lon);
      if (map && marker) {
        marker.setLatLng([lat, lon]);
        if (zoom) {
          map.flyTo([lat, lon], zoom, { duration: 0.65 });
        } else {
          map.panTo([lat, lon], { animate: true });
        }
      }
      if (shouldReverse) {
        setStatus('Resolving street & neighborhood...');
        fetch('/api/geo/reverse?lat=' + encodeURIComponent(Number(lat).toFixed(6)) + '&lon=' + encodeURIComponent(Number(lon).toFixed(6)))
          .then(function(r) { return r.ok ? r.json() : null; })
          .then(function(data) {
            if (data && !data.error) {
              applyGeoPayload(data, true);
              var summary = [data.street, data.neighborhood, data.district, data.province].filter(Boolean).join(', ');
              if (statusEl) statusEl.textContent = t('Pinned') + ': ' + summary;
            } else {
              setStatus('Coordinates saved; edit street or neighborhood manually if needed.');
            }
          })
          .catch(function() {
            setStatus('Coordinates saved; offline fallback active.');
          });
      }
    }

    function ensureMap() {
      if (mapInitDone || !mapCanvas || typeof window.L === 'undefined') return;
      mapInitDone = true;

      map = window.L.map(mapCanvas, { scrollWheelZoom: false, zoomControl: false }).setView([initLat, initLon], 13);
      window.L.control.zoom({ position: 'bottomright' }).addTo(map);
      syncTileLayer();

      var pinIcon = window.L.divIcon({
        className: 'bf-map-pin-icon',
        html: '<div class="bf-map-pin"><span class="bf-map-pin-pulse"></span><span class="bf-map-pin-body"></span></div>',
        iconSize: [34, 42],
        iconAnchor: [17, 42]
      });

      marker = window.L.marker([initLat, initLon], { draggable: true, icon: pinIcon }).addTo(map);
      updateCoords(initLat, initLon);

      map.on('click', function(ev) {
        movePin(ev.latlng.lat, ev.latlng.lng, null, true);
      });
      marker.on('dragend', function() {
        var pos = marker.getLatLng();
        movePin(pos.lat, pos.lng, null, true);
      });

      if (!themeObserver) {
        themeObserver = new MutationObserver(function() {
          if (!isSatellite) syncTileLayer();
        });
        themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
      }
    }

    var parentDetails = box.closest('details');
    if (parentDetails) {
      if (parentDetails.open) ensureMap();
      parentDetails.addEventListener('toggle', function() {
        if (parentDetails.open) {
          ensureMap();
          setTimeout(function() {
            if (map) map.invalidateSize();
          }, 75);
        }
      });
    } else {
      ensureMap();
    }

    if (layerBtn) {
      layerBtn.addEventListener('click', function() {
        isSatellite = !isSatellite;
        ensureMap();
        syncTileLayer();
      });
    }

    loadLocations().then(function(list) {
      provinces = Array.isArray(list) ? list : [];
      if (provInput && provInput.value) {
        selectedProvince = findProvinceObj(provInput.value);
        if (distInput && distInput.value) {
          selectedDistrict = findDistrictObj(selectedProvince, distInput.value);
          if (selectedDistrict) ensureNeighborhoodsLoaded();
        }
      }

      attachAutocomplete(provInput, {
        getItems: function() { return provinces; },
        getLabel: function(p) { return p.name; },
        getMeta: function(p) { return String(p.plate).padStart(2, '0') + ' · ' + p.districts.length + ' ' + t('districts'); },
        onSelect: function(p) {
          selectedProvince = p;
          selectedDistrict = null;
          currentNeighborhoods = [];
          loadedDistrictId = null;
          if (distInput) distInput.value = '';
          if (subInput) subInput.value = '';
          if (neighInput) neighInput.value = '';
          ensureMap();
          movePin(p.lat, p.lon, 10, false);
          if (statusEl) statusEl.textContent = p.name + ' (' + p.districts.length + ' ' + t('districts') + ')';
          if (distInput) distInput.focus();
        }
      });

      if (provInput) {
        provInput.addEventListener('change', function() {
          selectedProvince = findProvinceObj(provInput.value);
        });
      }

      attachAutocomplete(distInput, {
        getItems: function() {
          var provObj = selectedProvince || findProvinceObj(provInput ? provInput.value : '');
          if (provObj && Array.isArray(provObj.districts)) {
            return provObj.districts;
          }
          var merged = [];
          for (var i = 0; i < provinces.length; i++) {
            for (var j = 0; j < provinces[i].districts.length; j++) {
              merged.push({ id: provinces[i].districts[j].id, name: provinces[i].districts[j].name, prov: provinces[i] });
            }
          }
          return merged;
        },
        getLabel: function(d) { return d.name; },
        getMeta: function(d) { return d.prov ? d.prov.name : (selectedProvince ? selectedProvince.name : ''); },
        onSelect: function(d) {
          if (d.prov && provInput) {
            selectedProvince = d.prov;
            provInput.value = d.prov.name;
          }
          selectedDistrict = d;
          currentNeighborhoods = [];
          loadedDistrictId = null;
          if (subInput) subInput.value = '';
          if (neighInput) neighInput.value = '';

          var provName = selectedProvince ? selectedProvince.name : (provInput ? provInput.value : '');
          setStatus('Loading neighborhoods & centering map...');
          loadNeighborhoods(d.id).then(function(nbList) {
            currentNeighborhoods = nbList;
            loadedDistrictId = d.id;
            if (subController) subController.refresh();
            if (neighController) neighController.refresh();
            if (statusEl && nbList.length) {
              statusEl.textContent = d.name + ' · ' + nbList.length + ' ' + t('neighborhoods ready');
            }
          });

          fetch('/api/geo/search?q=' + encodeURIComponent(d.name) + '&province=' + encodeURIComponent(provName))
            .then(function(r) { return r.ok ? r.json() : []; })
            .then(function(items) {
              if (items && items.length && items[0].lat && items[0].lon) {
                ensureMap();
                movePin(parseFloat(items[0].lat), parseFloat(items[0].lon), 13, false);
              } else if (selectedProvince) {
                ensureMap();
                movePin(selectedProvince.lat, selectedProvince.lon, 11, false);
              }
            })
            .catch(function() {});

          if (subInput) subInput.focus();
        }
      });

      subController = attachAutocomplete(subInput, {
        emptyMessage: 'Select a district first to list official subdistricts & neighborhoods.',
        onFocus: function() { ensureNeighborhoodsLoaded(); },
        getItems: function() { return currentNeighborhoods; },
        getLabel: function(n) { return n; },
        onSelect: function(n) {
          var provName = selectedProvince ? selectedProvince.name : (provInput ? provInput.value : '');
          var distName = selectedDistrict ? selectedDistrict.name : (distInput ? distInput.value : '');
          if (neighInput && !neighInput.value.trim()) {
            neighInput.value = n;
          }
          fetch('/api/geo/search?q=' + encodeURIComponent(n) + '&district=' + encodeURIComponent(distName) + '&province=' + encodeURIComponent(provName))
            .then(function(r) { return r.ok ? r.json() : []; })
            .then(function(items) {
              if (items && items.length && items[0].lat && items[0].lon) {
                ensureMap();
                movePin(parseFloat(items[0].lat), parseFloat(items[0].lon), 15, false);
              }
            })
            .catch(function() {});
        }
      });

      neighController = attachAutocomplete(neighInput, {
        emptyMessage: 'Select a district first to list official neighborhoods.',
        onFocus: function() { ensureNeighborhoodsLoaded(); },
        getItems: function() { return currentNeighborhoods; },
        getLabel: function(n) { return n; },
        onSelect: function(n) {
          var provName = selectedProvince ? selectedProvince.name : (provInput ? provInput.value : '');
          var distName = selectedDistrict ? selectedDistrict.name : (distInput ? distInput.value : '');
          if (subInput && !subInput.value.trim()) {
            subInput.value = n;
          }
          fetch('/api/geo/search?q=' + encodeURIComponent(n + ' Mahallesi') + '&district=' + encodeURIComponent(distName) + '&province=' + encodeURIComponent(provName))
            .then(function(r) { return r.ok ? r.json() : []; })
            .then(function(items) {
              if (items && items.length && items[0].lat && items[0].lon) {
                ensureMap();
                movePin(parseFloat(items[0].lat), parseFloat(items[0].lon), 15, false);
              }
            })
            .catch(function() {});
        }
      });

      attachStreetAutocomplete(
        streetInput,
        function() {
          return {
            province: provInput ? provInput.value.trim() : '',
            district: distInput ? distInput.value.trim() : ''
          };
        },
        function(item) {
          if (item.lat && item.lon) {
            ensureMap();
            movePin(parseFloat(item.lat), parseFloat(item.lon), 17, false);
          }
          applyGeoPayload(item, false);
          if (streetInput && item.street) streetInput.value = item.street;
          setStatus('Address filled from map search.');
        }
      );
    });

    if (searchInput && searchMenu) {
      var searchTimer = null;
      var lastSearchResults = [];

      function closeSearchMenu() {
        searchMenu.hidden = true;
      }

      searchInput.addEventListener('input', function() {
        var q = searchInput.value.trim();
        clearTimeout(searchTimer);
        if (q.length < 2) {
          closeSearchMenu();
          return;
        }
        searchTimer = setTimeout(function() {
          var prov = provInput ? provInput.value.trim() : '';
          var dist = distInput ? distInput.value.trim() : '';
          var url = '/api/geo/search?q=' + encodeURIComponent(q) + '&province=' + encodeURIComponent(prov) + '&district=' + encodeURIComponent(dist);
          fetch(url)
            .then(function(r) { return r.ok ? r.json() : []; })
            .then(function(items) {
              lastSearchResults = Array.isArray(items) ? items : [];
              if (!lastSearchResults.length) {
                searchMenu.innerHTML = '<div class="ac-empty">' + escapeHtml(t('No street/place found. Try clicking on the map.')) + '</div>';
                searchMenu.hidden = false;
                return;
              }
              searchMenu.innerHTML = lastSearchResults
                .map(function(item, idx) {
                  return (
                    '<div class="ac-item" data-sidx="' + idx + '">' +
                      '<span>' + escapeHtml(item.display_name) + '</span>' +
                    '</div>'
                  );
                })
                .join('');
              searchMenu.hidden = false;
            })
            .catch(function() { closeSearchMenu(); });
        }, 350);
      });

      searchMenu.addEventListener('mousedown', function(e) {
        var el = e.target.closest('.ac-item[data-sidx]');
        if (!el) return;
        e.preventDefault();
        var item = lastSearchResults[parseInt(el.getAttribute('data-sidx'), 10)];
        if (!item) return;
        closeSearchMenu();
        searchInput.value = item.street || item.neighborhood || item.display_name.split(',')[0];
        if (item.lat && item.lon) {
          ensureMap();
          movePin(parseFloat(item.lat), parseFloat(item.lon), 16, false);
        }
        applyGeoPayload(item, true);
        setStatus('Address filled from map search.');
      });

      document.addEventListener('click', function(e) {
        if (!searchInput.parentNode.contains(e.target)) closeSearchMenu();
      });
    }

    if (locateBtn) {
      locateBtn.addEventListener('click', function() {
        if (!navigator.geolocation) {
          setStatus('Geolocation is not supported in this browser.');
          return;
        }
        setStatus('Detecting current location...');
        navigator.geolocation.getCurrentPosition(
          function(pos) {
            ensureMap();
            movePin(pos.coords.latitude, pos.coords.longitude, 16, true);
          },
          function() {
            setStatus('Location permission denied or unavailable.');
          },
          { enableHighAccuracy: true, timeout: 8000 }
        );
      });
    }
  }

  document.addEventListener('DOMContentLoaded', function() {
    document.querySelectorAll('[data-address-picker]').forEach(initAddressPicker);
  });
})();
