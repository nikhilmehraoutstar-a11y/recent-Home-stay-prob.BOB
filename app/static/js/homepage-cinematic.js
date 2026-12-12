/* StayLocal cinematic hero. No scroll, visibility, tap, click, pause or seek handlers. */
(() => {
  "use strict";

  const hero = document.querySelector(".sl-cinematic-hero");
  if (!hero) return;

  const film = hero.querySelector("#sl-hero-film");
  const source = film ? film.querySelector("source[data-desktop-src]") : null;
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  let introFinished = false;

  if (!film || !source) return;

  // Prepare a muted inline background and select the mobile-sized source when needed.
  film.autoplay = false;
  film.removeAttribute("autoplay");
  film.controls = false;
  film.removeAttribute("controls");
  film.muted = true;
  film.defaultMuted = true;
  film.volume = 0;
  film.loop = true;
  film.playsInline = true;
  film.preload = "auto";
  film.setAttribute("muted", "");
  film.setAttribute("playsinline", "");
  film.setAttribute("webkit-playsinline", "");
  film.setAttribute("loop", "");
  film.setAttribute("disablepictureinpicture", "");
  film.setAttribute("disableremoteplayback", "");
  film.setAttribute("controlslist", "nodownload noplaybackrate noremoteplayback");
  film.setAttribute("aria-hidden", "true");
  film.tabIndex = -1;

  const useMobileSource = window.matchMedia("(max-width: 760px)").matches;
  source.src = useMobileSource ? source.dataset.mobileSrc : source.dataset.desktopSrc;
  film.load();

  // Split the two words into staggered letters while keeping the original heading accessible.
  const wordInners = hero.querySelectorAll(".sl-cinematic-word-inner");
  wordInners.forEach((inner, wordIndex) => {
    const word = inner.dataset.word || inner.textContent.trim();
    inner.replaceChildren();
    Array.from(word).forEach((character, index) => {
      const letter = document.createElement("span");
      letter.className = "sl-cinematic-letter";
      letter.textContent = character;
      const baseDelay = wordIndex === 0 ? 0.14 : 0.52;
      letter.style.setProperty("--sl-letter-delay", `${baseDelay + index * 0.075}s`);
      letter.setAttribute("aria-hidden", "true");
      inner.appendChild(letter);
    });
  });

  const startBackgroundFilm = () => {
    if (introFinished) return;
    introFinished = true;
    hero.classList.add("is-intro-finished");

    // Muted autoplay is attempted exactly once, after the final LOCAL letter completes.
    film.muted = true;
    film.defaultMuted = true;
    film.volume = 0;
    film.loop = true;
    film.playsInline = true;
    film.controls = false;
    film.removeAttribute("controls");
    film.autoplay = true;
    film.setAttribute("autoplay", "");

    film.addEventListener("playing", () => {
      hero.classList.add("is-video-playing");
    }, { once: true });

    const playback = film.play();
    if (playback && typeof playback.catch === "function") {
      playback.catch((error) => {
        // No manual play UI is added. The poster remains the no-control fallback.
        console.warn("StayLocal hero autoplay was blocked by browser policy:", error);
      });
    }
  };

  if (reducedMotion) {
    // The heading is static for reduced-motion users; start the decorative background after paint.
    hero.querySelectorAll(".sl-cinematic-letter").forEach((letter) => {
      letter.style.opacity = "1";
      letter.style.transform = "none";
    });
    requestAnimationFrame(startBackgroundFilm);
    return;
  }

  const finalWord = hero.querySelector(".sl-cinematic-word--local .sl-cinematic-word-inner");
  const finalLetters = finalWord ? finalWord.querySelectorAll(".sl-cinematic-letter") : [];
  const lastLetter = finalLetters.length ? finalLetters[finalLetters.length - 1] : null;

  if (!lastLetter) {
    startBackgroundFilm();
    return;
  }

  // Register the real animation completion before starting the letter animations.
  lastLetter.addEventListener("animationend", (event) => {
    if (event.animationName === "sl-cinematic-letter-in") startBackgroundFilm();
  }, { once: true });
  document.body.classList.add("sl-cinematic-intro");
})();
