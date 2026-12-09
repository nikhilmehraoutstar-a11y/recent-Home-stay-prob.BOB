/* ===================== HOMEPAGE SLIDESHOW CONFIGURATION =====================
   Change the image paths, style, and interval here.
   intervalMs: 5000 means the next image appears every five seconds.
   Styles: "hero", "carousel", or "kenburns".
   Replace every [REPLACE ALT] value with a final image description.
   ============================================================================ */
const SJ_HOMEPAGE_SLIDESHOW_CONFIG = {
  style: "hero",
  intervalMs: 5000,
  startIndex: 0,
  images: [
    {
      src: "/static/images/hero-slideshow/slide-01.webp",
      filename: "sasha-kaunas-67-sOi7mVIk-unsplash.jpg",
      alt: "REPLACE ALT: bright bedroom with a white bed and timber-framed windows"
    },
    {
      src: "/static/images/hero-slideshow/slide-02.webp",
      filename: "valeriia-bugaiova-_pPHgeHz1uk-unsplash.jpg",
      alt: "REPLACE ALT: resort swimming pool with palm trees at sunset"
    },
    {
      src: "/static/images/hero-slideshow/slide-03.webp",
      filename: "hotel-lal-garh-fort-and-palace-8MlIUsU1U1M-unsplash.jpg",
      alt: "REPLACE ALT: traditional bedroom with carved wooden furniture"
    },
    {
      src: "/static/images/hero-slideshow/slide-04.webp",
      filename: "ikshana-productions-PaZxnNKvTNg-unsplash.jpg",
      alt: "REPLACE ALT: spacious bedroom with dark wood furniture and blue chairs"
    },
    {
      src: "/static/images/hero-slideshow/slide-05.webp",
      filename: "sasha-kaunas-67-sOi7mVIk-unsplash-duplicate.jpg",
      alt: "REPLACE ALT: second copy of the bright bedroom with timber-framed windows"
    },
    {
      src: "/static/images/hero-slideshow/slide-06.webp",
      filename: "sirav-talwar-J8Z2XplBLKM-unsplash.jpg",
      alt: "REPLACE ALT: illuminated hotel pool and courtyard at night"
    }
  ]
};

(() => {
  const init = () => {
    const root = document.querySelector("[data-homepage-slideshow]");
    if (!root) return;

    const track = root.querySelector("[data-slideshow-track]");
    const styleSelect = root.querySelector("[data-slideshow-style]");
    const previousButton = root.querySelector("[data-slideshow-previous]");
    const nextButton = root.querySelector("[data-slideshow-next]");
    const pauseButton = root.querySelector("[data-slideshow-pause]");
    const indicators = root.querySelector("[data-slideshow-indicators]");
    const counter = root.querySelector("[data-slideshow-counter]");
    const status = root.querySelector("[data-slideshow-status]");
    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

    let slides = [];
    let currentIndex = Math.max(0, Number(SJ_HOMEPAGE_SLIDESHOW_CONFIG.startIndex) || 0);
    let timer = null;
    let manuallyPaused = reducedMotion.matches;
    let hovering = false;
    let focusWithin = false;
    let touchStartX = null;
    let touchStartY = null;

    const pad = value => String(value).padStart(2, "0");

    function stopTimer() {
      if (timer) window.clearInterval(timer);
      timer = null;
    }

    function syncPauseControl() {
      const isPaused = manuallyPaused || reducedMotion.matches;
      pauseButton.textContent = isPaused ? "▶" : "Ⅱ";
      pauseButton.setAttribute("aria-pressed", String(isPaused));
      pauseButton.setAttribute(
        "aria-label",
        reducedMotion.matches
          ? "Automatic slideshow disabled by reduced-motion preference"
          : isPaused ? "Play slideshow" : "Pause slideshow"
      );
    }

    function scheduleTimer() {
      stopTimer();
      syncPauseControl();
      if (
        !manuallyPaused &&
        !hovering &&
        !focusWithin &&
        !reducedMotion.matches &&
        slides.length > 1
      ) {
        timer = window.setInterval(() => goTo(currentIndex + 1, false), SJ_HOMEPAGE_SLIDESHOW_CONFIG.intervalMs);
      }
    }

    function updateIndicators() {
      Array.from(indicators.children).forEach((dot, position) => {
        dot.setAttribute("aria-current", position === currentIndex ? "true" : "false");
        dot.setAttribute("aria-label", "Show image " + (position + 1) + " of " + slides.length);
      });
      counter.textContent = pad(currentIndex + 1) + " / " + pad(slides.length);
    }

    function applyCurrentSlide() {
      if (!slides.length) return;
      const style = root.dataset.style || "hero";
      if (style === "carousel") {
        track.style.transform = "translateX(" + (-currentIndex * 100) + "%)";
      } else {
        track.style.transform = "translateX(0)";
      }

      slides.forEach((slide, position) => {
        const isCurrent = position === currentIndex;
        slide.node.classList.toggle("is-active", isCurrent);
        slide.node.setAttribute("aria-hidden", isCurrent ? "false" : "true");
        slide.node.setAttribute("aria-label", "Image " + (position + 1) + " of " + slides.length);
      });

      updateIndicators();

      if (style === "kenburns") {
        const image = slides[currentIndex].image;
        image.style.animation = "none";
        void image.offsetWidth;
        image.style.animation = "";
      }

      status.textContent = "Image " + (currentIndex + 1) + " of " + slides.length;
    }

    function goTo(requestedIndex, restartTimer = true) {
      if (!slides.length) return;
      currentIndex = ((requestedIndex % slides.length) + slides.length) % slides.length;
      applyCurrentSlide();
      if (restartTimer) scheduleTimer();
    }

    function removeBrokenSlide(node) {
      const failedIndex = slides.findIndex(slide => slide.node === node);
      if (failedIndex < 0) return;

      const wasCurrent = failedIndex === currentIndex;
      node.remove();
      slides.splice(failedIndex, 1);
      const dot = indicators.children[failedIndex];
      if (dot) dot.remove();

      if (!slides.length) {
        stopTimer();
        counter.textContent = "00 / 00";
        status.textContent = "No slideshow images could be loaded.";
        previousButton.disabled = true;
        nextButton.disabled = true;
        pauseButton.disabled = true;
        return;
      }

      if (failedIndex < currentIndex) currentIndex -= 1;
      else if (wasCurrent) currentIndex = currentIndex % slides.length;

      applyCurrentSlide();
      scheduleTimer();
    }

    function buildSlides() {
      track.replaceChildren();
      indicators.replaceChildren();
      slides = [];

      SJ_HOMEPAGE_SLIDESHOW_CONFIG.images.forEach((item, originalIndex) => {
        const figure = document.createElement("figure");
        figure.className = "sj-hero-slide";
        figure.setAttribute("role", "group");
        figure.setAttribute("aria-roledescription", "slide");
        figure.setAttribute("aria-label", "Image " + (originalIndex + 1) + " of " + SJ_HOMEPAGE_SLIDESHOW_CONFIG.images.length);

        const image = document.createElement("img");
        image.alt = item.alt || "REPLACE ALT: " + (item.filename || ("image " + (originalIndex + 1)));
        image.loading = originalIndex < 2 ? "eager" : "lazy";
        image.decoding = "async";
        image.draggable = false;
        image.addEventListener("error", () => removeBrokenSlide(figure), { once: true });

        figure.appendChild(image);
        track.appendChild(figure);
        slides.push({ node: figure, image: image });

        const dot = document.createElement("button");
        dot.type = "button";
        dot.className = "sj-slideshow-dot";
        dot.addEventListener("click", () => goTo(slides.findIndex(slide => slide.node === figure)));
        indicators.appendChild(dot);

        image.src = item.src;
      });

      if (!slides.length) {
        counter.textContent = "00 / 00";
        status.textContent = "Add slideshow images to the configuration.";
        return;
      }

      currentIndex = Math.min(currentIndex, slides.length - 1);
      goTo(currentIndex, false);
      scheduleTimer();
    }

    function setStyle(style) {
      const supportedStyles = ["hero", "carousel", "kenburns"];
      root.dataset.style = supportedStyles.includes(style) ? style : "hero";
      styleSelect.value = root.dataset.style;
      goTo(currentIndex);
    }

    previousButton.addEventListener("click", () => goTo(currentIndex - 1));
    nextButton.addEventListener("click", () => goTo(currentIndex + 1));
    pauseButton.addEventListener("click", () => {
      manuallyPaused = !manuallyPaused;
      scheduleTimer();
    });
    styleSelect.addEventListener("change", event => setStyle(event.target.value));

    root.addEventListener("mouseenter", () => { hovering = true; scheduleTimer(); });
    root.addEventListener("mouseleave", () => { hovering = false; scheduleTimer(); });
    root.addEventListener("focusin", () => { focusWithin = true; scheduleTimer(); });
    root.addEventListener("focusout", event => {
      if (!root.contains(event.relatedTarget)) {
        focusWithin = false;
        scheduleTimer();
      }
    });

    root.addEventListener("keydown", event => {
      if (event.target.closest("select, input, textarea")) return;
      if (event.key === "ArrowLeft") {
        event.preventDefault();
        goTo(currentIndex - 1);
      } else if (event.key === "ArrowRight") {
        event.preventDefault();
        goTo(currentIndex + 1);
      }
    });

    root.addEventListener("touchstart", event => {
      const touch = event.changedTouches[0];
      touchStartX = touch.clientX;
      touchStartY = touch.clientY;
    }, { passive: true });

    root.addEventListener("touchend", event => {
      if (touchStartX === null) return;
      const touch = event.changedTouches[0];
      const deltaX = touch.clientX - touchStartX;
      const deltaY = touch.clientY - touchStartY;
      if (Math.abs(deltaX) > 45 && Math.abs(deltaX) > Math.abs(deltaY)) {
        goTo(currentIndex + (deltaX < 0 ? 1 : -1));
      }
      touchStartX = null;
      touchStartY = null;
    }, { passive: true });

    if (typeof reducedMotion.addEventListener === "function") {
      reducedMotion.addEventListener("change", scheduleTimer);
    } else if (typeof reducedMotion.addListener === "function") {
      reducedMotion.addListener(scheduleTimer);
    }

    styleSelect.value = SJ_HOMEPAGE_SLIDESHOW_CONFIG.style;
    root.dataset.style = SJ_HOMEPAGE_SLIDESHOW_CONFIG.style;
    buildSlides();
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init, { once: true });
  } else {
    init();
  }
})();
