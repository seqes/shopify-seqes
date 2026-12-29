/**
 *  @class
 *  @function ImageTextOverlay
 */

if (!customElements.get('image-with-text-overlay')) {
  class ImageTextOverlay extends HTMLElement {
    constructor() {
      super();

      this.tl = false;
      this.splittext = false;
      this.observers = [];
    }
    stopObservers() {
      this.observers.forEach(function (observer) { observer.disconnect(); });
      this.observers = [];
    }
    connectedCallback() {
      if (document.body.classList.contains('animations-true') && typeof gsap !== 'undefined') {
        this.prepareAnimations();
      }
    }
    disconnectedCallback() {
      this.stopObservers();
      if (document.body.classList.contains('animations-true') && typeof gsap !== 'undefined') {
        if (this.tl) {
          // Fuera de la portada el texto solo esta oculto por la animacion preparada: antes de soltarla
          // se lleva a su estado final, asi el texto queda visible si la seccion se quita y vuelve
          // (por ejemplo, al reordenar en el editor de temas).
          if (!this.classList.contains('image-with-text-overlay--first')) this.tl.progress(1);
          this.tl.kill();
        }
        if (this.splittext) this.splittext.revert();
      }
    }
    prepareAnimations() {
      let section = this,
        property = (gsap.getProperty("html", "--header-height") + gsap.getProperty("html", "--header-offset")) + 'px';

      const fontsReady = (typeof window.SeqesFontsReady === 'function')
        ? window.SeqesFontsReady(1500)
        : (document.fonts && document.fonts.ready ? document.fonts.ready : Promise.resolve());

      // La primera seccion de la pagina (portada) conserva su entrada de siempre: nace oculta por CSS
      // y se muestra al cargar. En las demas el texto nace visible y la animacion es un extra:
      // solo se prepara si toda la seccion esta bajo la pantalla y el navegador puede avisar cuando entra.
      const isFirst = section.classList.contains('image-with-text-overlay--first');

      fontsReady.then(function () {
        if (!isFirst) {
          const start = section.getBoundingClientRect();
          if (start.top < window.innerHeight || typeof IntersectionObserver === 'undefined') {
            return;
          }
        }

        let button_offset = 0;

        section.splittext = new SplitText(section.querySelectorAll('.image-with-text-overlay--heading, p:not(.subheading)'), {
          type: 'lines, words',
          linesClass: 'line-child'
        });

        section.tl = gsap.timeline({ paused: true });

        if (section.querySelector('.subheading')) {
          section.tl
            .fromTo(section.querySelector('.subheading'), {
              opacity: 0
            }, {
              duration: 0.75,
              opacity: 0.6
            }, 0);

          button_offset += 0.5;
        }
        if (section.querySelector('.image-with-text-overlay--heading')) {
          let h3_duration = 0.8 + ((section.querySelectorAll('.image-with-text-overlay--heading .line-child div').length - 1) * 0.08);
          section.tl
            .set(section.querySelector('.image-with-text-overlay--heading'), {
              visibility: 'visible'
            }, 0)
            .from(section.querySelectorAll('.image-with-text-overlay--heading .line-child div'), {
              duration: h3_duration,
              yPercent: '100',
              stagger: 0.08
            }, 0);
          button_offset += h3_duration;
        }
        if (section.querySelector('.rte p')) {
          let p_duration = 0.8 + ((section.querySelectorAll('.rte p .line-child div').length - 1) * 0.02);
          section.tl
            .set(section.querySelectorAll('.rte p'), {
              visibility: 'visible'
            }, 0)
            .from(section.querySelectorAll('.rte p .line-child div'), {
              duration: p_duration,
              yPercent: '100',
              stagger: 0.02
            }, 0);
          button_offset += p_duration;
        }
        if (section.querySelectorAll('.button').length) {
          let i = 1;
          section.querySelectorAll('.button').forEach((item) => {
            section.tl.fromTo(item, {
              autoAlpha: 0
            }, {
              duration: 0.5,
              autoAlpha: 1
            }, ((button_offset * 0.4) + (i - 1) * 0.1));
            i++;
          });
        }

        if (!isFirst) {
          // El aviso lo da el navegador mirando la posicion real de la seccion en cada momento, asi no
          // depende de posiciones calculadas al cargar (que quedan viejas si la pagina cambia de alto
          // mientras cargan imagenes o carruseles, y dejaban el texto sin aparecer).
          // Se muestra cuando el borde superior cruza la mitad de la pantalla (igual que antes) o cuando
          // la seccion completa ya esta a la vista.
          const reveal = function (entries) {
            for (let i = 0; i < entries.length; i++) {
              if (entries[i].isIntersecting) {
                section.stopObservers();
                if (section.tl) section.tl.play();
                return;
              }
            }
          };
          section.observers = [
            new IntersectionObserver(reveal, { rootMargin: '0px 0px -50% 0px', threshold: 0 }),
            new IntersectionObserver(reveal, { threshold: 0.99 })
          ];
          section.observers.forEach(function (observer) { observer.observe(section); });
          return;
        }

        if (typeof ScrollTrigger !== 'undefined') {
          ScrollTrigger.create({
            trigger: section,
            start: "top center",
            onEnter: function () { section.tl.play(); }
          });
        }

        const rect = section.getBoundingClientRect();
        if (rect.top < window.innerHeight && rect.bottom > 0) {
          section.tl.play();
        }

        setTimeout(function () {
          if (section.tl && !section.tl.isActive() && section.tl.progress() === 0) {
            const r = section.getBoundingClientRect();
            if (r.top < window.innerHeight && r.bottom > 0) {
              section.tl.progress(1);
            }
          }
        }, 2500);
      });

      if (isFirst) {
        setTimeout(function () {
          section.querySelectorAll('.image-with-text-overlay--heading, .rte p, .subheading, .button').forEach(function (el) {
            const cs = getComputedStyle(el);
            if (cs.visibility === 'hidden' || parseFloat(cs.opacity) === 0) {
              el.style.visibility = 'visible';
              el.style.opacity = '';
            }
          });
        }, 3000);
      }

      if (section.querySelector('.thb-parallax-image')) {
        gsap.fromTo(section.querySelectorAll('.thb-parallax-image'), {
          y: '-8%'
        }, {
          y: '8%',
          ease: 'none',
          scrollTrigger: {
            trigger: section,
            scrub: 1,
            start: () => `top bottom`,
            end: () => `bottom top+=${property}`,
            onUpdate: () => {
              property = (gsap.getProperty("html", "--header-height") + gsap.getProperty("html", "--header-offset")) + 'px';
            }
          }
        });
      }
    }
  }
  customElements.define('image-with-text-overlay', ImageTextOverlay);
}