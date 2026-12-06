document.addEventListener("DOMContentLoaded", () => {
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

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
    if (modalBadge) modalBadge.textContent = trigger.getAttribute("data-modal-badge") || "Jabalpur";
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
});
