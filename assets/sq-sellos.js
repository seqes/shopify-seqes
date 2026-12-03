/* Sellos animados (Seqes, 2026-12): una vuelta al aparecer en pantalla y otra al pasar el mouse o tocar. */
(() => {
  const iniciar = (lista) => {
    if (lista.dataset.sqListo) return;
    lista.dataset.sqListo = '1';
    if ('IntersectionObserver' in window) {
      const obs = new IntersectionObserver((entradas) => {
        if (entradas.some((e) => e.isIntersecting)) {
          lista.classList.add('is-visible');
          obs.disconnect();
        }
      }, { threshold: 0.4 });
      obs.observe(lista);
    } else {
      lista.classList.add('is-visible');
    }
    lista.querySelectorAll('.logo-list__logo').forEach((logo) => {
      const girar = () => {
        logo.classList.remove('is-girando');
        void logo.offsetWidth;
        logo.classList.add('is-girando');
      };
      logo.addEventListener('mouseenter', girar);
      logo.addEventListener('click', girar);
    });
  };
  const todas = () => document.querySelectorAll('[data-sq-sellos]').forEach(iniciar);
  todas();
  document.addEventListener('shopify:section:load', todas);
})();
