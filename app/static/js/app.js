document.addEventListener("DOMContentLoaded", () => {
  // Keep check-out strictly after check-in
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

  // Accessible mobile menu drawer
  const menuBtn = document.getElementById("mobile-menu-toggle");
  const drawer = document.getElementById("mobile-menu-drawer");
  if (menuBtn && drawer) {
    const closeDrawer = () => {
      drawer.classList.add("hidden");
      menuBtn.setAttribute("aria-expanded", "false");
    };
    menuBtn.addEventListener("click", () => {
      const isOpen = !drawer.classList.contains("hidden");
      if (isOpen) {
        closeDrawer();
      } else {
        drawer.classList.remove("hidden");
        menuBtn.setAttribute("aria-expanded", "true");
      }
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") closeDrawer();
    });
  }

  // Staggered entrance animations respecting prefers-reduced-motion
  const revealNodes = document.querySelectorAll("[data-reveal]");
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (reducedMotion || !("IntersectionObserver" in window)) {
    revealNodes.forEach((el) => el.classList.add("is-visible"));
    return;
  }

  const observer = new IntersectionObserver(
    (entries) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting) {
          const delay = entry.target.getAttribute("data-reveal-delay") || "0";
          entry.target.style.transitionDelay = `${delay}ms`;
          entry.target.classList.add("is-visible");
          observer.unobserve(entry.target);
        }
      });
    },
    { threshold: 0.1, rootMargin: "0px 0px -24px 0px" }
  );

  revealNodes.forEach((el) => observer.observe(el));
});
