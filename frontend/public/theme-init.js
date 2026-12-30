(function () {
  try {
    var stored = localStorage.getItem('transcribe-theme');
    var dark =
      stored === 'dark' ||
      (stored !== 'light' &&
        window.matchMedia('(prefers-color-scheme: dark)').matches);
    document.documentElement.classList.toggle('dark', dark);
    document.documentElement.style.colorScheme = dark ? 'dark' : 'light';
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute('content', dark ? '#0A0B13' : '#F8F9FD');
  } catch (error) {
    /* préférence système gérée par le CSS si le stockage est indisponible */
  }
})();
