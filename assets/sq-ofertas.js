/*
  Ofertas por cantidad (Seqes, 2026-12).

  1. <sq-ofertas>: el cliente elige 1, 2 o 3 unidades.
     - Modo 'ficha': escribe la cantidad en el formulario de compra del tema (Agregar al carrito y
       Comprar ahora usan el mismo campo), así que no cambia el flujo del tema ni la atribución.
     - Modo 'seccion': tiene su propio botón; agrega al carrito y lleva al carrito.
     - Si el nivel elegido trae regalo, lo agrega al carrito con una propiedad privada (_sq_regalo).
  2. Guardián del carrito (en todas las páginas): si las unidades del producto bajan del mínimo, saca
     el regalo, para que no quede cobrado a precio completo.

  El descuento real lo pone Shopify (descuentos automáticos nativos). Este archivo no calcula precios
  de cobro: solo elige la cantidad y muestra.
*/
(function () {
  if (window.SqOfertas) return;

  var PROP_REGALO = '_sq_regalo';
  var PROP_DESDE = '_sq_regalo_desde';

  function fmt(pesos) {
    return '$' + String(Math.round(pesos)).replace(/\B(?=(\d{3})+(?!\d))/g, '.');
  }

  function rutas() {
    var r = (window.theme && window.theme.routes) || {};
    var root = (window.Shopify && window.Shopify.routes && window.Shopify.routes.root) || '/';
    return {
      add: (r.cart_add_url || root + 'cart/add') + '.js',
      change: (r.cart_change_url || root + 'cart/change') + '.js',
      cart: root + 'cart.js',
      cartUrl: r.cart_url || root + 'cart',
    };
  }

  function json(url, body) {
    var opts = { headers: { 'Content-Type': 'application/json', Accept: 'application/json' } };
    if (body) {
      opts.method = 'POST';
      opts.body = JSON.stringify(body);
    }
    return fetch(url, opts).then(function (r) {
      return r.json().then(function (d) {
        if (!r.ok) throw d;
        return d;
      });
    });
  }

  function refrescarCarrito() {
    document.documentElement.dispatchEvent(new CustomEvent('cart:refresh', { bubbles: true }));
  }

  function actualizarCuotas(total) {
    document.querySelectorAll('[data-sq-cuotas]').forEach(function (el) {
      var n = parseInt(el.getAttribute('data-sq-cuotas'), 10);
      var span = el.querySelector('[data-sq-cuota]');
      if (n > 1 && span) span.textContent = fmt(Math.ceil(total / n));
    });
  }

  /* Agrega el regalo si el carrito tiene al menos `desde` unidades del producto y aún no lo tiene. */
  function asegurarRegalo(regaloId, productoId, desde) {
    var R = rutas();
    return json(R.cart).then(function (cart) {
      var unidades = 0;
      var yaEsta = false;
      cart.items.forEach(function (it) {
        var p = it.properties || {};
        if (p[PROP_REGALO]) {
          if (String(p[PROP_REGALO]) === String(productoId)) yaEsta = true;
        } else if (String(it.product_id) === String(productoId)) {
          unidades += it.quantity;
        }
      });
      if (yaEsta || unidades < desde) return false;
      var props = {};
      props[PROP_REGALO] = String(productoId);
      props[PROP_DESDE] = String(desde);
      return json(R.add, { items: [{ id: Number(regaloId), quantity: 1, properties: props }] }).then(function () {
        return true;
      });
    });
  }

  /* Guardián: saca o deja en 1 cada regalo según las unidades de su producto. */
  var revisando = false;
  var otraVez = false; /* un cambio llegó durante la revisión: se revisa de nuevo al terminar */
  function revisarRegalos() {
    if (revisando) {
      otraVez = true;
      return Promise.resolve(false);
    }
    revisando = true;
    otraVez = false;
    var R = rutas();
    return json(R.cart)
      .then(function (cart) {
        var unidades = {};
        var regalos = [];
        cart.items.forEach(function (it) {
          var p = it.properties || {};
          if (p[PROP_REGALO]) regalos.push(it);
          else unidades[it.product_id] = (unidades[it.product_id] || 0) + it.quantity;
        });
        var cambios = [];
        regalos.forEach(function (it) {
          var p = it.properties;
          var desde = parseInt(p[PROP_DESDE] || '3', 10);
          var tiene = unidades[p[PROP_REGALO]] || 0;
          var debe = tiene >= desde ? 1 : 0;
          if (it.quantity !== debe) cambios.push({ id: it.key, quantity: debe });
        });
        return cambios
          .reduce(function (pr, c) {
            return pr.then(function () {
              return json(R.change, c);
            });
          }, Promise.resolve())
          .then(function () {
            return cambios.length > 0;
          });
      })
      .catch(function () {
        return false;
      })
      .then(function (cambio) {
        revisando = false;
        if (cambio) refrescarCarrito();
        if (otraVez) return revisarRegalos();
        return cambio;
      });
  }

  class SqOfertas extends HTMLElement {
    connectedCallback() {
      if (this.dataset.listo) return;
      this.dataset.listo = '1';
      this.form = this.dataset.form ? document.getElementById(this.dataset.form) : null;
      this.esFicha = this.dataset.modo === 'ficha';
      this.addEventListener('change', this.refrescar.bind(this));

      if (this.esFicha && this.form) {
        if (this.dataset.ocultarCantidad === 'true') {
          this.cantidades().forEach(function (q) {
            var caja = q.closest('quantity-selector');
            var wrap = caja && caja.parentElement;
            if (wrap) wrap.classList.add('sq-of-oculto');
          });
        }
        /* Fase de captura en document: corre antes del handler del tema, que lee el formulario. */
        var self = this;
        document.addEventListener(
          'submit',
          function (e) {
            if (e.target === self.form) {
              self.aplicar();
              self.pendienteRegalo = !!self.dataset.regalo && self.unidades() >= self.desde();
            }
          },
          true
        );
        document.addEventListener(
          'click',
          function (e) {
            if (e.target.closest && self.form.contains(e.target)) self.aplicar();
          },
          true
        );
        /* Cambio de variante: recalcula precios con el precio de la variante nueva. */
        document.addEventListener('product:variant-change', function (e) {
          var d = e.detail || {};
          var v = d.variant;
          if (!v || typeof v.price !== 'number') return;
          if (d.sectionId && self.dataset.form !== 'product-form-' + d.sectionId) return;
          self.dataset.variante = v.id;
          self.recalcular(Math.floor(v.price / 100), Math.floor((v.compare_at_price || 0) / 100));
        });
        document.addEventListener('cart:item-added', function () {
          if (!self.pendienteRegalo) return;
          self.pendienteRegalo = false;
          asegurarRegalo(self.dataset.regalo, self.dataset.producto, self.desde()).then(function (agregado) {
            if (agregado) refrescarCarrito();
          });
        });
      }

      if (!this.esFicha) {
        var boton = this.parentElement && this.parentElement.querySelector('[data-sq-of-comprar]');
        if (boton) boton.addEventListener('click', this.comprarSeccion.bind(this));
      }
      this.refrescar();
    }

    desde() {
      return parseInt(this.dataset.regaloDesde || '3', 10);
    }

    seleccionado() {
      return this.querySelector('input[type="radio"]:checked');
    }

    unidades() {
      var s = this.seleccionado();
      return s ? parseInt(s.value, 10) : 1;
    }

    cantidades() {
      if (!this.form) return [];
      var id = this.form.getAttribute('id'); // form.id choca con el input name="id"
      var qs = Array.prototype.slice.call(
        document.querySelectorAll('input[name="quantity"][form="' + id + '"], #' + id + ' input[name="quantity"]')
      );
      /* Si el tema no pinta la caja de cantidad, se crea un campo oculto propio: sin él se agregaría 1. */
      if (!qs.length) {
        var h = document.createElement('input');
        h.type = 'hidden';
        h.name = 'quantity';
        h.value = '1';
        h.setAttribute('form', id);
        h.setAttribute('data-sq-of-qty', '');
        this.appendChild(h);
        qs = [h];
      }
      return qs;
    }

    /* Recalcula precios con otro precio unitario (en pesos), igual que el Liquid:
       descuento por unidad redondeado hacia abajo, como lo cobra Shopify. */
    recalcular(precio, lista) {
      this.querySelectorAll('input[type="radio"]').forEach(function (r) {
        var n = parseInt(r.value, 10);
        var pct = parseInt(r.getAttribute('data-pct') || '0', 10);
        var total = (precio - Math.floor((precio * pct) / 100)) * n;
        var sinDesc = precio * n;
        var ahorro = sinDesc - total;
        var tachado = n === 1 && lista > precio ? lista : ahorro > 0 ? sinDesc : 0;
        r.setAttribute('data-total', total);
        var opt = r.closest('.sq-of__opt');
        var ahora = opt.querySelector('.sq-of__ahora');
        var antes = opt.querySelector('.sq-of__antes');
        var ah = opt.querySelector('.sq-of__ahorro');
        if (ahora) ahora.textContent = fmt(total);
        if (antes) {
          antes.textContent = fmt(tachado);
          antes.hidden = !(tachado > total);
        }
        if (ah) ah.textContent = 'Ahorras ' + fmt(ahorro);
      });
      this.refrescar();
    }

    aplicar() {
      var u = String(this.unidades());
      this.cantidades().forEach(function (q) {
        q.value = u;
      });
    }

    refrescar() {
      var sel = this.seleccionado();
      this.querySelectorAll('.sq-of__opt').forEach(function (opt) {
        opt.classList.toggle('is-selected', opt.contains(sel));
      });
      this.aplicar();
      if (sel) actualizarCuotas(parseInt(sel.getAttribute('data-total'), 10));
      /* "Comprar ahora" va directo al pago sin pasar por el carrito: con regalo se ocultaría el regalo. */
      if (this.form && this.dataset.ocultarComprarAhora === 'true') {
        var conRegalo = !!this.dataset.regalo && this.unidades() >= this.desde();
        this.form.classList.toggle('sq-of-sin-comprar-ahora', conRegalo);
      }
    }

    comprarSeccion(e) {
      e.preventDefault();
      var boton = e.currentTarget;
      var R = rutas();
      var items = [{ id: Number(this.dataset.variante), quantity: this.unidades() }];
      boton.classList.add('loading');
      boton.setAttribute('aria-disabled', 'true');
      var self = this;
      json(R.add, { items: items })
        .then(function () {
          /* Si el regalo falla (por ejemplo, agotado), las unidades ya entraron: se va igual al carrito. */
          if (!self.dataset.regalo) return;
          return asegurarRegalo(self.dataset.regalo, self.dataset.producto, self.desde()).catch(function () {});
        })
        .then(function () {
          window.location.href = R.cartUrl;
        })
        .catch(function (err) {
          boton.classList.remove('loading');
          boton.removeAttribute('aria-disabled');
          var msg = self.parentElement.querySelector('[data-sq-of-error]');
          if (msg) {
            msg.hidden = false;
            msg.textContent = (err && (err.description || err.message)) || 'No se pudo agregar al carrito.';
          }
        });
    }
  }

  window.SqOfertas = { revisarRegalos: revisarRegalos };
  if (!customElements.get('sq-ofertas')) customElements.define('sq-ofertas', SqOfertas);

  document.addEventListener('line-item:change:end', revisarRegalos);
  if (/\/cart\/?$/.test(window.location.pathname)) revisarRegalos();
})();
