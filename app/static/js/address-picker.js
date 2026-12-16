(function() {
  'use strict';

  var LOCATIONS_URL = '/static/data/turkey_locations.json';
  var locationsPromise = null;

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
      currentItems = rankMatches(all, query, options.getLabel).slice(0, 40);
      activeIdx = -1;
      if (!currentItems.length) {
        closeMenu();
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
      var el = e.target.closest('.ac-item');
      if (!el) return;
      e.preventDefault();
      selectItem(parseInt(el.getAttribute('data-idx'), 10));
    });

    document.addEventListener('click', function(e) {
      if (!wrap.contains(e.target)) closeMenu();
    });

    return { close: closeMenu };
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
    var coordPill = box.querySelector('.geo-coord-pill');
    var statusEl = box.querySelector('.geo-status-note');

    var initLat = parseFloat(box.getAttribute('data-init-lat') || (latInput && latInput.value) || '39.900000');
    var initLon = parseFloat(box.getAttribute('data-init-lon') || (lonInput && lonInput.value) || '32.850000');
    if (isNaN(initLat)) initLat = 39.9;
    if (isNaN(initLon)) initLon = 32.85;

    var provinces = [];
    var selectedProvince = null;
    var map = null;
    var marker = null;
    var mapInitDone = false;

    function updateCoords(lat, lon) {
      var latStr = Number(lat).toFixed(6);
      var lonStr = Number(lon).toFixed(6);
      if (latInput) latInput.value = latStr;
      if (lonInput) lonInput.value = lonStr;
      if (coordPill) coordPill.textContent = latStr + ', ' + lonStr;
    }

    function setStatus(msg) {
      if (statusEl) statusEl.textContent = msg || '';
    }

    function findProvinceObj(name) {
      var target = normTR(name);
      if (!target) return null;
      for (var i = 0; i < provinces.length; i++) {
        if (normTR(provinces[i].name) === target) return provinces[i];
      }
      return null;
    }

    function applyGeoPayload(data, overwriteAll) {
      if (!data) return;
      if (data.province && provInput && (overwriteAll || !provInput.value.trim() || data.province !== provInput.value)) {
        var matched = findProvinceObj(data.province);
        provInput.value = matched ? matched.name : data.province;
        selectedProvince = matched;
      }
      if (data.district && distInput) distInput.value = data.district;
      if (subInput && (data.subdistrict || data.district)) {
        subInput.value = data.subdistrict || data.district;
      }
      if (neighInput && data.neighborhood) neighInput.value = data.neighborhood;
      if (streetInput && data.street) streetInput.value = data.street;
    }

    function movePin(lat, lon, zoom, shouldReverse) {
      updateCoords(lat, lon);
      if (map && marker) {
        marker.setLatLng([lat, lon]);
        if (zoom) {
          map.setView([lat, lon], zoom);
        } else {
          map.panTo([lat, lon]);
        }
      }
      if (shouldReverse) {
        setStatus('Resolving street & neighborhood...');
        fetch('/api/geo/reverse?lat=' + encodeURIComponent(Number(lat).toFixed(6)) + '&lon=' + encodeURIComponent(Number(lon).toFixed(6)))
          .then(function(r) { return r.ok ? r.json() : null; })
          .then(function(data) {
            if (data && !data.error) {
              applyGeoPayload(data, true);
              setStatus('Location pinned: ' + [data.street, data.neighborhood, data.district, data.province].filter(Boolean).join(', '));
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

      if (window.L.Icon && window.L.Icon.Default) {
        window.L.Icon.Default.mergeOptions({
          iconUrl: '/static/vendor/leaflet/images/marker-icon.png',
          iconRetinaUrl: '/static/vendor/leaflet/images/marker-icon-2x.png',
          shadowUrl: '/static/vendor/leaflet/images/marker-shadow.png'
        });
      }

      map = window.L.map(mapCanvas, { scrollWheelZoom: false }).setView([initLat, initLon], 12);
      window.L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
        maxZoom: 19,
        attribution: '&copy; OpenStreetMap contributors'
      }).addTo(map);

      marker = window.L.marker([initLat, initLon], { draggable: true }).addTo(map);
      updateCoords(initLat, initLon);

      map.on('click', function(ev) {
        movePin(ev.latlng.lat, ev.latlng.lng, null, true);
      });
      marker.on('dragend', function() {
        var pos = marker.getLatLng();
        movePin(pos.lat, pos.lng, null, true);
      });
    }

    var parentDetails = box.closest('details');
    if (parentDetails) {
      if (parentDetails.open) {
        ensureMap();
      }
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

    loadLocations().then(function(list) {
      provinces = Array.isArray(list) ? list : [];
      if (provInput && provInput.value) {
        selectedProvince = findProvinceObj(provInput.value);
      }

      attachAutocomplete(provInput, {
        getItems: function() { return provinces; },
        getLabel: function(p) { return p.name; },
        getMeta: function(p) { return String(p.plate).padStart(2, '0') + ' · ' + p.districts.length + ' districts'; },
        onSelect: function(p) {
          selectedProvince = p;
          if (distInput) distInput.value = '';
          ensureMap();
          movePin(p.lat, p.lon, 10, false);
          setStatus('Selected ' + p.name + ' (' + p.districts.length + ' districts available).');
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
              merged.push({ name: provinces[i].districts[j], prov: provinces[i] });
            }
          }
          return merged;
        },
        getLabel: function(d) { return typeof d === 'string' ? d : d.name; },
        getMeta: function(d) { return typeof d === 'string' ? (selectedProvince ? selectedProvince.name : '') : d.prov.name; },
        onSelect: function(d) {
          var distName = typeof d === 'string' ? d : d.name;
          if (typeof d !== 'string' && d.prov && provInput) {
            selectedProvince = d.prov;
            provInput.value = d.prov.name;
          }
          if (subInput && !subInput.value.trim()) {
            subInput.value = distName;
          }
          var provName = selectedProvince ? selectedProvince.name : (provInput ? provInput.value : '');
          setStatus('Centering map on ' + distName + '...');
          fetch('/api/geo/search?q=' + encodeURIComponent(distName) + '&province=' + encodeURIComponent(provName))
            .then(function(r) { return r.ok ? r.json() : []; })
            .then(function(items) {
              if (items && items.length && items[0].lat && items[0].lon) {
                ensureMap();
                movePin(parseFloat(items[0].lat), parseFloat(items[0].lon), 13, false);
                setStatus('Map centered on ' + distName + ', ' + provName + '. Click map or search a street.');
              } else if (selectedProvince) {
                ensureMap();
                movePin(selectedProvince.lat, selectedProvince.lon, 11, false);
              }
            })
            .catch(function() {});
        }
      });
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
                searchMenu.innerHTML = '<div class="ac-empty">No street/place found. Try clicking on the map.</div>';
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
            .catch(function() {
              closeSearchMenu();
            });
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
