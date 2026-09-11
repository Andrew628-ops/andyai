// Apply the saved appearance before the page paints, including when storage is blocked.
(() => {
  let theme = "light";
  try {
    const saved = localStorage.getItem("andyai.theme");
    if (saved === "dark" || saved === "light") theme = saved;
  } catch {
    // The theme switch still works for this page when storage is unavailable.
  }
  document.documentElement.dataset.theme = theme;
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content", theme === "dark" ? "#17161d" : "#fbfafc");
})();
