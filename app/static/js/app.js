// Client-side helper to keep check-out after check-in
document.addEventListener("DOMContentLoaded", () => {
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
});
