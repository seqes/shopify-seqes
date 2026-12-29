if (typeof gsap !== 'undefined') {
  gsap.defaults({ ease: Power4.easeOut });
  gsap.config({ nullTargetWarn: false });
  // Etapa 5: con "reducir movimiento" activado en el sistema, las animaciones de entrada
  // corren casi al instante (el contenido igual termina visible). Sin esa preferencia no cambia nada.
  if (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    gsap.globalTimeline.timeScale(100);
  }
  if (typeof ScrollTrigger !== 'undefined') {
    gsap.registerPlugin(ScrollTrigger);
  }
}
