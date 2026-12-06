/* Sellos animados (Seqes, 2026-12): una vuelta al aparecer en pantalla y otra al pasar el mouse o tocar. */
(() => {
  const iniciar = (lista) => {
    if (lista.dataset.sqListo) return;
    lista.dataset.sqListo = '1';
    // Íconos sin trazar hasta que la lista aparezca (solo con JS: sin JS se ven completos).
    lista.classList.add('sq-pendiente');
    if ('IntersectionObserver' in window) {
      const obs = new IntersectionObserver((entradas) => {
        if (entradas.some((e) => e.isIntersecting)) {
          requestAnimationFrame(() => {
            lista.classList.add('sq-visible');
            lista.classList.remove('sq-pendiente');
          });
          obs.disconnect();
        }
      }, { threshold: 0.4 });
      obs.observe(lista);
    } else {
      lista.classList.add('sq-visible');
      lista.classList.remove('sq-pendiente');
    }
    // Fichas (logo-list) y home (Texto con íconos: solo el ícono, no el texto).
    lista.querySelectorAll('.logo-list__logo, .text-with-icons__icon').forEach((logo) => {
      const girar = () => {
        logo.classList.remove('sq-girando');
        void logo.offsetWidth;
        logo.classList.add('sq-girando');
      };
      logo.addEventListener('mouseenter', girar);
      logo.addEventListener('click', girar);
    });
  };
  const todas = () => document.querySelectorAll('[data-sq-sellos]').forEach(iniciar);
  todas();
  document.addEventListener('shopify:section:load', todas);
})();
