// Runs before first paint so the page never flashes the wrong theme.
(function () {
  var theme = null;
  try { theme = localStorage.getItem('werewolf-theme'); } catch (e) { /* storage may be blocked */ }
  if (theme !== 'light' && theme !== 'dark') {
    theme = window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark';
  }
  document.documentElement.dataset.theme = theme;
})();
