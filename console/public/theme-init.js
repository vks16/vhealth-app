// Apply the saved theme before first paint. External file (not inline) so the
// Content-Security-Policy in public/_headers can keep script-src 'self'.
(function () {
  try {
    var t = localStorage.getItem('vh-theme') || 'system';
    document.documentElement.setAttribute('data-theme', t);
  } catch (e) {}
})();
