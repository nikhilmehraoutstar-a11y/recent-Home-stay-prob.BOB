document.addEventListener("DOMContentLoaded", () => {
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  // Reading a message thread changes server state, so send an explicit
  // same-origin POST carrying the page's CSRF token instead of mutating on GET.
  const markThreadReadForm = document.querySelector("[data-mark-thread-read]");
  if (markThreadReadForm) {
    const csrfToken = markThreadReadForm.querySelector('input[name="csrf_token"]')?.value;
    if (csrfToken) {
      fetch(markThreadReadForm.action, {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "X-CSRF-Token": csrfToken,
          "X-Requested-With": "XMLHttpRequest",
        },
      }).catch(() => {});
    }
  }

  // 1. Keep check-out strictly after check-in
  const ci = document.querySelector('input[name="check_in"]');
  const co = document.querySelector('input[name="check_out"]');
  if (ci && co) {
    ci.addEventListener("change", () => {
      if (ci.value && (!co.value || co.value <= ci.value)) {
        const next = new Date(ci.value);
        next.setDate(next.getDate() + 1);
        co.value = next.toISOString().split("T")[0];
      }
      co.min = ci.value;
    });
  }

  // 2. Transparent-to-frosted navbar on scroll + hero parallax
  const header = document.getElementById("site-header");
  const heroSection = document.querySelector(".sj-hero");
  let lastScrollY = window.scrollY || 0;
  let scrollDirection = "down";
  let ticking = false;

  const updateScrollEffects = () => {
    const y = window.scrollY || 0;
    if (y > lastScrollY + 2) {
      scrollDirection = "down";
    } else if (y < lastScrollY - 2) {
      scrollDirection = "up";
    }
    lastScrollY = y;

    if (header) {
      header.classList.toggle("is-scrolled", y > 40);
    }
    if (heroSection && !reducedMotion) {
      const shift = Math.min(80, y * 0.22);
      heroSection.style.setProperty("--hero-shift", `${shift}px`);
    }
    ticking = false;
  };

  window.addEventListener(
    "scroll",
    () => {
      if (!ticking) {
        window.requestAnimationFrame(updateScrollEffects);
        ticking = true;
      }
    },
    { passive: true }
  );
  updateScrollEffects();

  // 3. Accessible mobile navigation drawer with open/close transition
  const menuBtn = document.getElementById("mobile-menu-toggle");
  const drawer = document.getElementById("mobile-menu-drawer");
  if (menuBtn && drawer) {
    const closeDrawer = () => {
      drawer.classList.remove("is-open");
      drawer.setAttribute("aria-hidden", "true");
      menuBtn.setAttribute("aria-expanded", "false");
    };
    const openDrawer = () => {
      drawer.classList.add("is-open");
      drawer.setAttribute("aria-hidden", "false");
      menuBtn.setAttribute("aria-expanded", "true");
    };
    menuBtn.addEventListener("click", () => {
      if (drawer.classList.contains("is-open")) closeDrawer();
      else openDrawer();
    });
    drawer.querySelectorAll("a").forEach((link) => {
      link.addEventListener("click", closeDrawer);
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && drawer.classList.contains("is-open")) {
        closeDrawer();
        menuBtn.focus();
      }
    });
  }

  // 4. Bidirectional scroll animations (Down scroll AND Up scroll)
  const revealNodes = document.querySelectorAll("[data-scroll-reveal]");
  if (reducedMotion || !("IntersectionObserver" in window)) {
    revealNodes.forEach((el) => el.classList.add("is-inview"));
  } else {
    const observer = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          const el = entry.target;
          if (entry.isIntersecting) {
            const delay = el.getAttribute("data-reveal-delay") || "0";
            el.style.transitionDelay = `${delay}ms`;
            el.classList.add("is-inview");
          } else {
            // Reset delay and update directional entry when scrolling past so up-scroll reverses smoothly
            el.style.transitionDelay = "0ms";
            el.setAttribute("data-scroll-dir", entry.boundingClientRect.top > 0 ? "down" : "up");
            el.classList.remove("is-inview");
          }
        });
      },
      { threshold: 0.08, rootMargin: "0px 0px -16px 0px" }
    );
    revealNodes.forEach((el) => observer.observe(el));
  }

  // 5. Tactile Tap / Press Ripple Interaction
  if (!reducedMotion) {
    document.addEventListener("pointerdown", (e) => {
      const target = e.target.closest(".btn-olive, .btn-olive-glass, .sj-tappable");
      if (!target) return;
      const rect = target.getBoundingClientRect();
      const size = Math.max(rect.width, rect.height) * 0.9;
      const ripple = document.createElement("span");
      ripple.className = "sj-ripple";
      ripple.style.width = `${size}px`;
      ripple.style.height = `${size}px`;
      ripple.style.left = `${e.clientX - rect.left - size / 2}px`;
      ripple.style.top = `${e.clientY - rect.top - size / 2}px`;
      target.appendChild(ripple);
      ripple.addEventListener("animationend", () => ripple.remove(), { once: true });
    });
  }

  // 6. Global Popup / Modal & Quick-View System
  const modal = document.getElementById("sj-modal");
  const modalCloseBtn = document.getElementById("sj-modal-close");
  const modalTitle = document.getElementById("sj-modal-title");
  const modalBadge = document.getElementById("sj-modal-badge");
  const modalImg = document.getElementById("sj-modal-img");
  const modalPrice = document.getElementById("sj-modal-price");
  const modalDesc = document.getElementById("sj-modal-desc");
  const modalCta = document.getElementById("sj-modal-cta");
  let lastFocusedTrigger = null;

  const closeModal = () => {
    if (!modal) return;
    modal.classList.remove("is-open");
    modal.setAttribute("aria-hidden", "true");
    document.body.style.overflow = "";
    if (lastFocusedTrigger) {
      lastFocusedTrigger.focus();
      lastFocusedTrigger = null;
    }
  };

  const openModalWithData = (trigger) => {
    if (!modal) return;
    lastFocusedTrigger = trigger;
    if (modalTitle) modalTitle.textContent = trigger.getAttribute("data-modal-title") || "";
    if (modalBadge) modalBadge.textContent = trigger.getAttribute("data-modal-badge") || "All Cities";
    if (modalImg) {
      modalImg.src = trigger.getAttribute("data-modal-img") || "";
      modalImg.alt = trigger.getAttribute("data-modal-title") || "Stay preview";
    }
    if (modalPrice) modalPrice.textContent = trigger.getAttribute("data-modal-price") || "";
    if (modalDesc) modalDesc.textContent = trigger.getAttribute("data-modal-desc") || "";
    if (modalCta) {
      const href = trigger.getAttribute("data-modal-href") || "/#explore-stays";
      const label = trigger.getAttribute("data-modal-cta") || "View & Book Stay";
      modalCta.href = href;
      modalCta.textContent = label;
    }
    modal.classList.add("is-open");
    modal.setAttribute("aria-hidden", "false");
    document.body.style.overflow = "hidden";
    if (modalCloseBtn) modalCloseBtn.focus();
  };

  document.querySelectorAll("[data-open-modal]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      openModalWithData(btn);
    });
  });

  if (modalCloseBtn) modalCloseBtn.addEventListener("click", closeModal);
  if (modal) {
    modal.addEventListener("click", (e) => {
      if (e.target === modal) closeModal();
    });
  }
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && modal && modal.classList.contains("is-open")) {
      closeModal();
    }
  });

  // 7. Privacy-safe property maps and host location picker
  const mapsConfigNode = document.getElementById("maps-runtime-config");
  let mapsConfig = { googleEnabled: false, apiKey: "", center: { lat: 20.5937, lng: 78.9629, zoom: 5 } };
  try {
    if (mapsConfigNode) mapsConfig = { ...mapsConfig, ...JSON.parse(mapsConfigNode.textContent) };
  } catch (_) {
    // Keep the OpenStreetMap fallback when configuration is malformed.
  }

  let googleMapsPromise;
  const reportGoogleMapsFailure = (reason) => {
    window.__stayLocalMapsAuthFailed = true;
    window.__stayLocalMapsFailureReason = reason;
    window.dispatchEvent(new CustomEvent("staylocal:maps-error", { detail: { reason } }));
  };
  const loadGoogleMaps = () => {
    if (window.__stayLocalMapsAuthFailed) return Promise.resolve(false);
    if (window.google && window.google.maps) return Promise.resolve(true);
    if (!mapsConfig.googleEnabled || !mapsConfig.apiKey) return Promise.resolve(false);
    if (googleMapsPromise) return googleMapsPromise;
    googleMapsPromise = new Promise((resolve) => {
      let settled = false;
      const finish = (ok) => {
        if (settled) return;
        settled = true;
        resolve(Boolean(ok && window.google && window.google.maps));
      };
      window.__stayLocalMapsLoaded = () => finish(!window.__stayLocalMapsAuthFailed);
      window.gm_authFailure = () => {
        reportGoogleMapsFailure("Google rejected the browser API key. Check that MAPS_API_KEY is a valid Maps key and that the Maps JavaScript API is enabled for it.");
        finish(false);
      };
      const script = document.createElement("script");
      script.async = true;
      script.src = `https://maps.googleapis.com/maps/api/js?key=${encodeURIComponent(mapsConfig.apiKey)}&v=weekly&loading=async&libraries=places&callback=__stayLocalMapsLoaded`;
      script.onerror = () => {
        reportGoogleMapsFailure("The Google Maps JavaScript API could not be downloaded. Check the network or use the OpenStreetMap fallback.");
        finish(false);
      };
      document.head.appendChild(script);
      window.setTimeout(() => {
        if (!settled) reportGoogleMapsFailure("Google Maps is taking too long to load. Check the network or use the OpenStreetMap fallback.");
        finish(false);
      }, 12000);
    });
    return googleMapsPromise;
  };

  let leafletPromise;
  const loadLeaflet = () => {
    if (window.L) return Promise.resolve(true);
    if (leafletPromise) return leafletPromise;
    leafletPromise = new Promise((resolve) => {
      let settled = false;
      const finish = (ok) => {
        if (settled) return;
        settled = true;
        resolve(Boolean(ok && window.L));
      };
      const css = document.createElement("link");
      css.rel = "stylesheet";
      css.href = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.css";
      document.head.appendChild(css);
      const script = document.createElement("script");
      script.src = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.js";
      script.onload = () => finish(true);
      script.onerror = () => finish(false);
      document.head.appendChild(script);
      window.setTimeout(() => finish(false), 8000);
    });
    return leafletPromise;
  };

  const defaultCenter = () => ({
    lat: Number(mapsConfig.center?.lat) || 20.5937,
    lng: Number(mapsConfig.center?.lng) || 78.9629,
    zoom: Number(mapsConfig.center?.zoom) || 12,
  });

  const makeInfoContent = (item) => {
    const card = document.createElement("article");
    card.className = "sj-map-preview";
    const link = document.createElement("a");
    link.href = item.href;
    link.className = "sj-map-preview__link";
    const image = document.createElement("img");
    image.src = item.photo;
    image.alt = item.title;
    image.loading = "lazy";
    const title = document.createElement("strong");
    title.textContent = item.title;
    const details = document.createElement("span");
    details.textContent = `${item.area} · ${item.price} / night`;
    link.append(image, title, details);
    card.append(link);
    return card;
  };

  const parseMapListings = () => {
    const dataNode = document.getElementById("search-map-listings");
    if (!dataNode) return [];
    try {
      const data = JSON.parse(dataNode.textContent || "[]");
      return Array.isArray(data) ? data : [];
    } catch (_) {
      return [];
    }
  };

  let searchMapInitialized = false;
  const initializeSearchMap = async () => {
    if (searchMapInitialized) return;
    const node = document.getElementById("search-results-map");
    if (!node) return;
    const listings = parseMapListings();
    const status = document.getElementById("search-map-status");
    const center = defaultCenter();
    let googleMap = null;
    let leafletMap = null;
    let leafletInitPromise = null;
    const renderOpenStreetMap = () => {
      if (leafletInitPromise) return leafletInitPromise;
      leafletInitPromise = (async () => {
        if (!await loadLeaflet()) return false;
        try {
          googleMap = null;
          node.replaceChildren();
          leafletMap = window.L.map(node).setView([center.lat, center.lng], center.zoom);
          window.L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
            maxZoom: 19,
            attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
          }).addTo(leafletMap);
          const bounds = [];
          listings.forEach((item) => {
            const position = [Number(item.latitude), Number(item.longitude)];
            const popup = document.createElement("div");
            popup.append(makeInfoContent(item));
            window.L.marker(position).addTo(leafletMap).bindPopup(popup);
            bounds.push(position);
          });
          if (bounds.length) leafletMap.fitBounds(bounds, { padding: [32, 32] });
          window.setTimeout(() => leafletMap.invalidateSize(), 80);
          searchMapInitialized = true;
          return true;
        } catch (_) {
          leafletMap = null;
          return false;
        }
      })();
      return leafletInitPromise;
    };
    window.addEventListener("staylocal:maps-error", async (event) => {
      if (status) status.textContent = `${event.detail?.reason || "Google Maps failed."} Switching to OpenStreetMap where available.`;
      if (await renderOpenStreetMap()) {
        if (status) status.textContent = `${event.detail?.reason || "Google Maps failed."} Showing OpenStreetMap instead.`;
      } else if (status) status.textContent = "Google Maps failed and OpenStreetMap could not load. You can keep browsing the property list.";
    }, { once: true });
    const useGoogle = await loadGoogleMaps();
    if (useGoogle && !window.__stayLocalMapsAuthFailed) {
      try {
        googleMap = new google.maps.Map(node, { center, zoom: center.zoom, mapTypeControl: false, streetViewControl: false });
        const infoWindow = new google.maps.InfoWindow();
        const bounds = new google.maps.LatLngBounds();
        listings.forEach((item) => {
          const position = { lat: Number(item.latitude), lng: Number(item.longitude) };
          const marker = new google.maps.Marker({ map: googleMap, position, title: item.title });
          marker.addListener("click", () => {
            infoWindow.setContent(makeInfoContent(item));
            infoWindow.open({ map: googleMap, anchor: marker });
          });
          bounds.extend(position);
        });
        if (listings.length) googleMap.fitBounds(bounds, 48);
        searchMapInitialized = true;
      } catch (_) {
        googleMap = null;
        // Map startup errors fall through to the OpenStreetMap renderer.
      }
    }
    if (!searchMapInitialized) await renderOpenStreetMap();
    if (status && window.__stayLocalMapsAuthFailed) {
      status.textContent = `${window.__stayLocalMapsFailureReason || "Google Maps failed to load."} OpenStreetMap is available if its map service loads.`;
    } else if (status && !listings.length) status.textContent = "No hosts have confirmed a property location for these results yet.";
    if (status && !searchMapInitialized) status.textContent = "Map unavailable right now. You can keep browsing the property list.";
  };

  document.querySelectorAll("[data-search-view]").forEach((button) => {
    button.addEventListener("click", () => {
      const showMap = button.dataset.searchView === "map";
      const list = document.getElementById("search-list-view");
      const mapView = document.getElementById("search-map-view");
      document.querySelectorAll("[data-search-view]").forEach((control) => {
        const active = control === button;
        control.setAttribute("aria-pressed", String(active));
        control.classList.toggle("bg-[#16705f]", active);
        control.classList.toggle("text-white", active);
        control.classList.toggle("text-[#10211e]", !active);
      });
      if (list) list.classList.toggle("hidden", showMap);
      if (mapView) mapView.classList.toggle("hidden", !showMap);
      if (showMap) initializeSearchMap();
    });
  });

  const initializeLocationPicker = async (root) => {
    const mapNode = root.querySelector("#host-location-map");
    const addressInput = root.querySelector('input[name="address"]');
    const latitudeInput = root.querySelector('input[name="latitude"]');
    const longitudeInput = root.querySelector('input[name="longitude"]');
    const confirmedInput = root.querySelector('input[name="location_confirmed"]');
    const status = root.querySelector("#location-status");
    const autoCompleteNode = root.querySelector("#address-autocomplete");
    const initialLat = Number(root.dataset.initialLat);
    const initialLng = Number(root.dataset.initialLng);
    const hasInitial = Number.isFinite(initialLat) && Number.isFinite(initialLng) && root.dataset.initialLat !== "" && root.dataset.initialLng !== "";
    const center = hasInitial ? { lat: initialLat, lng: initialLng, zoom: 16 } : {
      lat: Number(root.dataset.cityCenterLat) || defaultCenter().lat,
      lng: Number(root.dataset.cityCenterLng) || defaultCenter().lng,
      zoom: defaultCenter().zoom,
    };
    let marker = null;
    let googleMap = null;
    let leafletMap = null;
    let pendingLocation = null;
    let leafletInitPromise = null;

    const showStatus = (text) => { if (status) status.textContent = text; };
    const onLocationPicked = (lat, lng, formattedAddress = "") => {
      latitudeInput.value = Number(lat).toFixed(7);
      longitudeInput.value = Number(lng).toFixed(7);
      if (formattedAddress) addressInput.value = formattedAddress;
      if (confirmedInput) confirmedInput.checked = false;
      const label = addressInput.value.trim() || "Address not found; enter it above";
      showStatus(`Location selected (${Number(lat).toFixed(5)}, ${Number(lng).toFixed(5)}). ${label}. Review the pin and address, then confirm below.`);
    };
    const setPoint = (lat, lng) => {
      const position = { lat: Number(lat), lng: Number(lng) };
      if (googleMap) {
        if (!marker) {
          marker = new google.maps.Marker({ map: googleMap, position, draggable: true, title: "Property location" });
          marker.addListener("dragend", (event) => setPoint(event.latLng.lat(), event.latLng.lng()));
        } else marker.setPosition(position);
        googleMap.panTo(position);
      } else if (leafletMap) {
        if (!marker) {
          marker = window.L.marker([position.lat, position.lng], { draggable: true }).addTo(leafletMap);
          marker.on("dragend", (event) => {
            const point = event.target.getLatLng();
            setPoint(point.lat, point.lng, false);
          });
        } else marker.setLatLng([position.lat, position.lng]);
        leafletMap.panTo([position.lat, position.lng]);
      }
      onLocationPicked(position.lat, position.lng);
    };

    const renderOpenStreetMap = () => {
      if (leafletInitPromise) return leafletInitPromise;
      leafletInitPromise = (async () => {
        if (!await loadLeaflet()) return false;
        try {
          if (googleMap) {
            googleMap = null;
            marker = null;
            mapNode.replaceChildren();
          }
          leafletMap = window.L.map(mapNode).setView([center.lat, center.lng], center.zoom);
          window.L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
            maxZoom: 19,
            attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
          }).addTo(leafletMap);
          leafletMap.on("click", (event) => setPoint(event.latlng.lat, event.latlng.lng));
          if (pendingLocation) setPoint(pendingLocation.lat, pendingLocation.lng);
          else if (hasInitial) {
            setPoint(initialLat, initialLng);
            if (confirmedInput) confirmedInput.checked = root.dataset.initialConfirmed === "true";
          }
          window.setTimeout(() => leafletMap.invalidateSize(), 80);
          return true;
        } catch (_) {
          leafletMap = null;
          return false;
        }
      })();
      return leafletInitPromise;
    };
    window.addEventListener("staylocal:maps-error", async (event) => {
      showStatus(`${event.detail?.reason || "Google Maps failed to load."} Switching to OpenStreetMap where available. You can still search or place the pin manually.`);
      if (await renderOpenStreetMap()) {
        showStatus(pendingLocation
          ? `Current location found (${pendingLocation.lat.toFixed(5)}, ${pendingLocation.lng.toFixed(5)}). Enter or confirm the property address, review the pin, then confirm below.`
          : "Google Maps could not authenticate. OpenStreetMap is ready; search the address or place the pin manually.");
      } else {
        showStatus(pendingLocation
          ? `Current location found (${pendingLocation.lat.toFixed(5)}, ${pendingLocation.lng.toFixed(5)}); coordinates are filled in. The map is unavailable, so review the address and try reloading before confirming the pin.`
          : "Google Maps failed and OpenStreetMap could not load. Enter the address and try reloading before saving the pin.");
      }
    }, { once: true });

    // Attach this before waiting for remote map libraries so an early click is never lost.
    const locationButton = root.querySelector("[data-use-current-location]");
    if (locationButton) {
      locationButton.addEventListener("click", () => {
        if (!navigator.geolocation) {
          showStatus("This browser does not provide location access. Search for the address or place the pin manually.");
          return;
        }
        showStatus("Requesting your location. Allow location access in your browser if prompted…");
        try {
          navigator.geolocation.getCurrentPosition(
            (position) => {
              const lat = position.coords.latitude;
              const lng = position.coords.longitude;
              pendingLocation = { lat, lng };
              setPoint(lat, lng);
              showStatus(`Current location found (${lat.toFixed(5)}, ${lng.toFixed(5)}). Enter or confirm the property address, review the pin, then confirm below.`);
            },
            (error) => {
              const messages = {
                1: "Location permission was denied. Search for the address or place the pin manually.",
                2: "Your location is unavailable right now. Check your device location settings or place the pin manually.",
                3: "Finding your location timed out. Try again or search for the address manually.",
              };
              showStatus(messages[error?.code] || "Could not get your location. Search for the address or place the pin manually.");
            },
            { enableHighAccuracy: true, timeout: 15000, maximumAge: 0 },
          );
        } catch (_) {
          showStatus("The browser could not start location access. Check site permissions or place the pin manually.");
        }
      });
    }

    showStatus("Loading map… You can still search for an address while the map starts.");

    const useGoogle = await loadGoogleMaps();
    if (useGoogle && !window.__stayLocalMapsAuthFailed) {
      try {
        googleMap = new google.maps.Map(mapNode, {
          center: { lat: center.lat, lng: center.lng }, zoom: center.zoom,
          mapTypeControl: false, streetViewControl: false,
        });
        googleMap.addListener("click", (event) => setPoint(event.latLng.lat(), event.latLng.lng()));
        if (pendingLocation) {
          setPoint(pendingLocation.lat, pendingLocation.lng);
        } else if (hasInitial) {
          setPoint(initialLat, initialLng);
          if (confirmedInput) confirmedInput.checked = root.dataset.initialConfirmed === "true";
        }
        const places = await google.maps.importLibrary("places");
        if (places?.PlaceAutocompleteElement && autoCompleteNode) {
          autocompleteReady = true;
          const autocomplete = new places.PlaceAutocompleteElement();
          autocomplete.setAttribute("placeholder", "Search an address or place");
          autocomplete.className = "sj-place-autocomplete";
          autoCompleteNode.appendChild(autocomplete);
          autocomplete.addEventListener("gmp-select", async (event) => {
            try {
              const place = event.placePrediction.toPlace();
              await place.fetchFields({ fields: ["formattedAddress", "location"] });
              if (place.location) {
                onLocationPicked(place.location.lat(), place.location.lng(), place.formattedAddress || "");
                setPoint(place.location.lat(), place.location.lng(), false);
              }
            } catch (_) {
              showStatus("Address search could not retrieve that place. Try another search or place the pin manually.");
            }
          });
        } else {
          showStatus("Google Maps loaded, but address autocomplete is unavailable. Enter the address manually and place the pin on the map.");
        }
        if (pendingLocation) {
          showStatus(`Current location found (${pendingLocation.lat.toFixed(5)}, ${pendingLocation.lng.toFixed(5)}). Enter or confirm the property address, review the pin, then confirm below.`);
        } else if (hasInitial) {
          showStatus("Current saved pin loaded. Verify the address and pin before saving.");
        } else if (autocompleteReady) {
          showStatus("Map ready. Search an address, click the map, or use your current location.");
        }
      } catch (_) {
        googleMap = null;
      }
    }
    if (!googleMap && await renderOpenStreetMap()) {
      showStatus(pendingLocation
        ? `Current location found (${pendingLocation.lat.toFixed(5)}, ${pendingLocation.lng.toFixed(5)}). Enter or confirm the property address, review the pin, then confirm below.`
        : mapsConfig.googleEnabled && window.__stayLocalMapsAuthFailed
        ? `${window.__stayLocalMapsFailureReason || "Google Maps authentication failed."} OpenStreetMap is available; enter the address manually or place the pin.`
        : mapsConfig.googleEnabled
        ? "Google Maps could not load. OpenStreetMap is available; enter the address manually or place the pin."
        : "Google Maps is not configured. Enter the address manually and place the pin on the OpenStreetMap map.");
    } else if (!googleMap) {
      showStatus(pendingLocation
        ? `Current location found (${pendingLocation.lat.toFixed(5)}, ${pendingLocation.lng.toFixed(5)}); coordinates are filled in. The map is unavailable, so review the address and try reloading before confirming the pin.`
        : mapsConfig.googleEnabled
        ? "Google Maps failed to load and the OpenStreetMap fallback is unavailable. Check your connection and reload."
        : "Google Maps is not configured and the OpenStreetMap fallback is unavailable. Check your connection and reload.");
    }

    if (addressInput) {
      addressInput.addEventListener("input", () => {
        if (confirmedInput) confirmedInput.checked = false;
        if (latitudeInput.value && longitudeInput.value) {
          showStatus("Address changed. Verify the map pin and confirm the location again.");
        }
      });
    }
  };

  document.querySelectorAll("[data-location-picker]").forEach(initializeLocationPicker);

  const detailMap = document.getElementById("listing-detail-map");
  if (detailMap) {
    const detailStatus = document.getElementById("listing-detail-map-status");
    const markerEnabled = detailMap.dataset.markerEnabled === "true";
    if (!markerEnabled) {
      detailMap.classList.add("hidden");
      return;
    }
    const fallbackCenter = defaultCenter();
    const lat = markerEnabled ? Number(detailMap.dataset.lat) : fallbackCenter.lat;
    const lng = markerEnabled ? Number(detailMap.dataset.lng) : fallbackCenter.lng;
    const center = { lat, lng };
    let googleMap = null;
    let leafletMap = null;
    let leafletInitPromise = null;
    const renderOpenStreetMap = () => {
      if (leafletInitPromise) return leafletInitPromise;
      leafletInitPromise = (async () => {
        if (!await loadLeaflet()) return false;
        try {
          googleMap = null;
          detailMap.replaceChildren();
          leafletMap = window.L.map(detailMap).setView([lat, lng], markerEnabled ? 15 : 11);
          window.L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
            maxZoom: 19,
            attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
          }).addTo(leafletMap);
          if (markerEnabled) window.L.marker([lat, lng]).addTo(leafletMap);
          window.setTimeout(() => leafletMap.invalidateSize(), 80);
          return true;
        } catch (_) {
          leafletMap = null;
          return false;
        }
      })();
      return leafletInitPromise;
    };
    window.addEventListener("staylocal:maps-error", async (event) => {
      if (detailStatus) detailStatus.textContent = `${event.detail?.reason || "Google Maps failed to load."} Switching to OpenStreetMap where available.`;
      if (await renderOpenStreetMap() && detailStatus) detailStatus.textContent = "Google Maps could not authenticate. OpenStreetMap is showing the location instead.";
      else if (detailStatus) detailStatus.textContent = "Google Maps failed and OpenStreetMap could not load. The address and directions details remain available.";
    }, { once: true });
    (async () => {
      if (await loadGoogleMaps() && !window.__stayLocalMapsAuthFailed) {
        try {
          googleMap = new google.maps.Map(detailMap, { center, zoom: markerEnabled ? 15 : 11, mapTypeControl: false, streetViewControl: false });
          if (markerEnabled) new google.maps.Marker({ map: googleMap, position: center, title: "Property location" });
          return;
        } catch (_) { /* use OpenStreetMap below */ }
      }
      await renderOpenStreetMap();
    })();
  }


  // City hero slideshows (All Cities and Jabalpur only).
  // Timers run only while the hero is visible and the tab is foregrounded.
  const heroSlideshow = document.querySelector("[data-hero-slideshow]");
  if (heroSlideshow) {
    const slides = Array.from(heroSlideshow.querySelectorAll("[data-hero-slide]"));
    const slideInterval = 5000;
    let activeIndex = Math.max(0, slides.findIndex((slide) => slide.classList.contains("is-active")));
    let timerId = null;
    let heroIsVisible = false;
    const motionPreference = window.matchMedia("(prefers-reduced-motion: reduce)");
    const supportsObserver = "IntersectionObserver" in window;

    // Keep the hero visually intact while placeholder files are being replaced.
    heroSlideshow.addEventListener("error", (event) => {
      const image = event.target;
      if (!(image instanceof HTMLImageElement)) return;
      const fallback = image.dataset.fallbackSrc;
      if (fallback && image.getAttribute("src") !== fallback) {
        delete image.dataset.src;
        image.setAttribute("src", fallback);
      }
    }, true);

    const prepareSlide = (slide) => {
      if (slide.dataset.src && !slide.getAttribute("src")) {
        slide.setAttribute("src", slide.dataset.src);
        delete slide.dataset.src;
      }
    };
    // Start loading the first image only after the error fallback listener is ready.
    if (slides[activeIndex]) prepareSlide(slides[activeIndex]);

    const showSlide = (nextIndex) => {
      if (!slides.length) return;
      const next = slides[nextIndex];
      prepareSlide(next);
      slides.forEach((slide, index) => {
        slide.classList.toggle("is-active", index === nextIndex);
      });
      activeIndex = nextIndex;
    };

    const stopSlideshow = () => {
      if (timerId !== null) {
        window.clearInterval(timerId);
        timerId = null;
      }
    };

    const startSlideshow = () => {
      stopSlideshow();
      if (motionPreference.matches || !heroIsVisible || document.hidden || slides.length < 2) return;
      timerId = window.setInterval(() => {
        showSlide((activeIndex + 1) % slides.length);
      }, slideInterval);
    };

    if (supportsObserver) {
      const heroObserver = new IntersectionObserver((entries) => {
        heroIsVisible = Boolean(entries[0]?.isIntersecting);
        if (heroIsVisible) startSlideshow();
        else stopSlideshow();
      }, { threshold: 0.08 });
      heroObserver.observe(heroSlideshow);
    } else {
      heroIsVisible = true;
      startSlideshow();
    }

    document.addEventListener("visibilitychange", () => {
      if (document.hidden) stopSlideshow();
      else startSlideshow();
    });

    const onMotionPreferenceChange = () => {
      if (motionPreference.matches) {
        stopSlideshow();
        showSlide(0);
      } else {
        startSlideshow();
      }
    };
    if (typeof motionPreference.addEventListener === "function") {
      motionPreference.addEventListener("change", onMotionPreferenceChange);
    } else if (typeof motionPreference.addListener === "function") {
      motionPreference.addListener(onMotionPreferenceChange);
    }

    if (motionPreference.matches) showSlide(0);
    else if (!supportsObserver) startSlideshow();
  }

});
