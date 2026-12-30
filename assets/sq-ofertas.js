/*
  Ofertas por cantidad (Seqes, 2026-12).

  1. <sq-ofertas>: el cliente elige 1, 2 o 3 unidades.
     - Modo 'ficha': escribe la cantidad en el formulario de compra del tema (Agregar al carrito y
       Comprar ahora usan el mismo campo), así que no cambia el flujo del tema ni la atribución.
     - Modo 'seccion': tiene su propio botón; agrega al carrito y lleva al carrito.
     - Si el carrito llega a 3 unidades y el bloque trae extra (regalo o producto con descuento), lo
       agrega como línea propia con una propiedad privada (_sq_regalo) y una visible (Oferta), que se
       lee en el pedido. Si se sube a 3 desde el carrito (no desde la ficha), el extra no entra solo.
  2. Guardián del carrito (en todas las páginas): si las unidades del producto bajan del mínimo, saca
     el regalo, para que no quede cobrado a precio completo.

  3. Códigos por cantidad: si los niveles están vinculados a códigos de descuento (no automáticos), el
     carrito pone y cambia el código según las unidades (ver ajustarCodigos).

  El descuento real lo pone Shopify (descuentos automáticos o el código del nivel). Este archivo no calcula
  precios de cobro: solo elige la cantidad, muestra y elige qué código va.
*/
(function () {
  if (window.SqOfertas) return;

  var PROP_REGALO = '_sq_regalo';
  var PROP_DESDE = '_sq_regalo_desde';
  /* Propiedad visible (sin guion bajo): se lee en el carrito, el pago y el pedido del admin. */
  var PROP_OFERTA = 'Oferta';

  /* Montos con el formato de moneda de la tienda (el mismo que usa el filtro money de Liquid), para que la
     cuota y los precios que se recalculan aquí se vean igual que el resto de la página. En Chile:
     ${{amount_no_decimals_with_comma_separator}} -> $24.990 (punto de miles, sin decimales). Siempre se
     redondea a pesos enteros. */
  function fmt(pesos) {
    var formato =
      (window.theme && window.theme.settings && window.theme.settings.money_with_currency_format) ||
      '${{amount_no_decimals_with_comma_separator}}';
    var m = formato.match(/\{\{\s*(\w+)\s*\}\}/);
    var tipo = m ? m[1] : 'amount_no_decimals_with_comma_separator';
    var miles = /comma_separator/.test(tipo) ? '.' : /apostrophe/.test(tipo) ? "'" : ',';
    var numero = String(Math.round(pesos)).replace(/\B(?=(\d{3})+(?!\d))/g, miles);
    return m ? formato.replace(m[0], numero) : '$' + numero;
  }

  function rutas() {
    var r = (window.theme && window.theme.routes) || {};
    var root = (window.Shopify && window.Shopify.routes && window.Shopify.routes.root) || '/';
    return {
      add: (r.cart_add_url || root + 'cart/add') + '.js',
      change: (r.cart_change_url || root + 'cart/change') + '.js',
      update: (r.cart_update_url || root + 'cart/update') + '.js',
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
      return r.json().then(
        function (d) {
          if (!r.ok) {
            if (d && typeof d === 'object') d.sqStatus = r.status;
            throw d;
          }
          return d;
        },
        function (e) {
          if (!r.ok) throw { sqStatus: r.status };
          throw e;
        }
      );
    });
  }

  /* Como json(), pero ante un 429 (Shopify pide bajar el ritmo) reintenta con espera creciente. Solo para leer el
     carrito y poner códigos: un 429 no aplica el cambio, así que repetirlo no duplica nada. */
  var ESPERAS_429 = [500, 1000, 2000];
  function jsonReintento(url, body, intento) {
    intento = intento || 0;
    return json(url, body).catch(function (err) {
      var es429 = err && (err.status === 429 || err.sqStatus === 429);
      if (!es429 || intento >= ESPERAS_429.length) throw err;
      return new Promise(function (ok) {
        setTimeout(ok, ESPERAS_429[intento]);
      }).then(function () {
        return jsonReintento(url, body, intento + 1);
      });
    });
  }

  /* Cola: regalo y complemento se agregan uno después del otro (leer el carrito y agregar en paralelo
     podría pisar un cambio con otro). */
  var cola = Promise.resolve();
  var enCurso = 0; /* tareas en la cola: "Pagar" espera a que terminen (ver esperarAntesDePagar) */
  function enCola(fn) {
    enCurso++;
    var r = cola.then(fn);
    cola = r.then(
      function () {
        enCurso--;
      },
      function () {
        enCurso--;
      }
    );
    return r;
  }

  function refrescarCarrito() {
    document.documentElement.dispatchEvent(new CustomEvent('cart:refresh', { bubbles: true }));
  }

  function actualizarCuotas(total) {
    document.querySelectorAll('[data-sq-cuotas]').forEach(function (el) {
      var n = parseInt(el.getAttribute('data-sq-cuotas'), 10);
      var minimo = parseInt(el.getAttribute('data-sq-cuotas-minimo') || '0', 10);
      var span = el.querySelector('[data-sq-cuota]');
      if (n > 1 && span) span.textContent = fmt(Math.ceil(total / n));
      /* Bajo la compra mínima de las cuotas: "en compras desde $X" en vez del monto de la cuota. */
      var con = el.querySelector('[data-sq-cuotas-con]');
      var sin = el.querySelector('[data-sq-cuotas-sin]');
      if (con && sin) {
        con.hidden = total < minimo;
        sin.hidden = total >= minimo;
      }
    });
  }

  /* Descuento total de un nivel (en pesos), igual que el Liquid de sq-ofertas-cantidad:
     - porcentaje (vinculado): bp = puntos base; Shopify descuenta por unidad y redondea hacia abajo.
     - monto (vinculado): fijo por unidad (data-cada) o una vez sobre el total.
     - manual: suma = % de la 2ª (y 3ª) unidad, cobrado parejo: suma / n por unidad.
     - ninguno: vínculo inválido, sin descuento. */
  function descuentoNivel(r, precio, n) {
    var tipo = r.getAttribute('data-tipo') || 'manual';
    if (tipo === 'porcentaje') {
      return Math.floor((precio * parseInt(r.getAttribute('data-bp') || '0', 10)) / 10000) * n;
    }
    if (tipo === 'monto') {
      var monto = parseInt(r.getAttribute('data-monto') || '0', 10);
      if (r.getAttribute('data-cada') === 'true') return Math.min(monto, precio) * n;
      return Math.min(monto, precio * n);
    }
    if (tipo === 'ninguno') return 0;
    var suma = parseInt(r.getAttribute('data-suma') || '0', 10);
    return Math.floor((precio * suma) / (n * 100)) * n;
  }

  /* Códigos por cantidad (Rai, 2026-12-03). Un código de descuento no cambia solo: con PRUEBA2X puesto, subir
     a 3 unidades lo deja (sigue cumpliendo "2 o más") y no pone PRUEBA3X. Si los niveles están vinculados a
     códigos, el carrito guarda el mapa en el atributo privado _sq_codigos ({producto: "2:CODIGO,3:CODIGO"}) y
     después de cada cambio deja puesto el código del nivel más alto que se cumple. Solo toca los códigos de ese
     mapa: un código que escribió el cliente (newsletter, influencer) se mantiene. */
  var ATTR_CODIGOS = '_sq_codigos';

  function leerMapa(cart) {
    try {
      var m = JSON.parse((cart.attributes || {})[ATTR_CODIGOS] || '{}');
      return m && typeof m === 'object' ? m : {};
    } catch (e) {
      return {};
    }
  }

  function niveles(texto) {
    return String(texto || '')
      .split(',')
      .map(function (p) {
        var i = p.indexOf(':');
        return i > 0 ? { min: parseInt(p.slice(0, i), 10), code: p.slice(i + 1).trim() } : null;
      })
      .filter(function (x) {
        return x && x.min > 0 && x.code;
      });
  }

  /* Devuelve la promesa del carrito nuevo si hubo que cambiar algo; si no, false.
     extra = {productoId: "2:COD,3:COD"} del bloque que acaba de agregar (se guarda en el mapa). */
  function ajustarCodigos(cart, extra) {
    var mapa = leerMapa(cart);
    var mapaCambia = false;
    Object.keys(extra || {}).forEach(function (k) {
      if (mapa[k] !== extra[k]) {
        mapa[k] = extra[k];
        mapaCambia = true;
      }
    });
    var ids = Object.keys(mapa);
    if (!ids.length) return Promise.resolve(false);
    var unidades = {};
    cart.items.forEach(function (it) {
      var p = it.properties || {};
      if (p[PROP_REGALO] || p._sq_bundle) return;
      unidades[it.product_id] = (unidades[it.product_id] || 0) + it.quantity;
    });
    var gestionados = {};
    var deseados = [];
    ids.forEach(function (id) {
      /* "b:<producto>": código del "lleva también" (Rai, 2026-12-04). Va mientras el complemento de ese
         producto esté en el carrito junto a al menos 1 unidad del principal. */
      if (id.indexOf('b:') === 0) {
        var prod = id.slice(2);
        var cod = String(mapa[id] || '').trim();
        if (!cod) return;
        gestionados[cod.toUpperCase()] = true;
        var conComplemento = cart.items.some(function (it) {
          return String((it.properties || {})._sq_bundle || '') === prod;
        });
        if (conComplemento && (unidades[prod] || 0) >= 1) deseados.push(cod);
        return;
      }
      var mejor = null;
      niveles(mapa[id]).forEach(function (nv) {
        gestionados[nv.code.toUpperCase()] = true;
        if ((unidades[id] || 0) >= nv.min && (!mejor || nv.min > mejor.min)) mejor = nv;
      });
      if (mejor) deseados.push(mejor.code);
    });
    var actuales = (cart.discount_codes || []).map(function (d) {
      return d.code;
    });
    var nuevos = actuales
      .filter(function (c) {
        return !gestionados[String(c).toUpperCase()];
      })
      .concat(deseados);
    var norm = function (l) {
      return l
        .map(function (c) {
          return String(c).toUpperCase();
        })
        .sort()
        .join(',');
    };
    if (norm(nuevos) === norm(actuales) && !mapaCambia) return Promise.resolve(false);
    var body = { discount: nuevos.join(',') };
    if (mapaCambia) {
      body.attributes = {};
      body.attributes[ATTR_CODIGOS] = JSON.stringify(mapa);
    }
    return jsonReintento(rutas().update, body);
  }

  /* Mapa pendiente (Rai, 2026-12-30). El mapa y el código se ponían recién con cart:item-added: si el cliente
     cambiaba de página antes, el carrito quedaba sin mapa y pagaba sin descuento. Ahora, al enviar la ficha, el
     mapa del producto se guarda en sessionStorage; se aplica en la misma página o al cargar la siguiente (y al
     abrir el carrito o tocar "Pagar") y se borra cuando queda puesto con el producto ya en el carrito (si la otra
     página carga antes de que Shopify termine de agregar, se vuelve a intentar después). Vence a los 10 minutos.
     Si sessionStorage está bloqueado, queda en memoria: sirve en la misma página, no al cambiar de página.
     Formato guardado: {producto: {m: "2:COD,3:COD", t: fecha}}; al carrito va solo m, como siempre. */
  var VENCE_PENDIENTE = 10 * 60 * 1000;
  var CLAVE_PENDIENTE = 'sq_codigos_pendiente';
  var pendienteMem = {};

  function leerPendiente() {
    try {
      var s = window.sessionStorage.getItem(CLAVE_PENDIENTE);
      if (s) {
        var o = JSON.parse(s);
        if (o && typeof o === 'object') return o;
      }
    } catch (e) {}
    var copia = {};
    Object.keys(pendienteMem).forEach(function (k) {
      copia[k] = pendienteMem[k];
    });
    return copia;
  }

  function escribirPendiente(p) {
    pendienteMem = p;
    try {
      if (Object.keys(p).length) window.sessionStorage.setItem(CLAVE_PENDIENTE, JSON.stringify(p));
      else window.sessionStorage.removeItem(CLAVE_PENDIENTE);
    } catch (e) {}
  }

  function guardarPendiente(extra) {
    var p = leerPendiente();
    var ahora = Date.now();
    Object.keys(extra).forEach(function (k) {
      p[k] = { m: extra[k], t: ahora };
    });
    escribirPendiente(p);
  }

  /* Borra lo que ya quedó puesto con el producto en el carrito, o lo vencido. Si entretanto llegó otro mapa del
     mismo producto (otra fecha), ese se queda. */
  function borrarPendiente(hecho, cart) {
    var p = leerPendiente();
    var hay = {};
    (cart.items || []).forEach(function (it) {
      var pr = it.properties || {};
      if (!pr[PROP_REGALO] && !pr._sq_bundle) hay[it.product_id] = true;
    });
    var ahora = Date.now();
    Object.keys(hecho).forEach(function (k) {
      if (!p[k] || p[k].t !== hecho[k].t) return;
      if (hay[k] || !(ahora - p[k].t < VENCE_PENDIENTE)) delete p[k];
    });
    escribirPendiente(p);
  }

  function hayPendiente() {
    return Object.keys(leerPendiente()).length > 0;
  }

  /* Pone en el carrito el mapa pendiente (más extra, si viene) y el código que corresponde. true si cambió algo.
     Si falla, el pendiente se queda para el próximo intento. */
  function aplicarPendiente(extra) {
    var p = leerPendiente();
    var mapas = {};
    Object.keys(p).forEach(function (k) {
      if (p[k] && typeof p[k].m === 'string') mapas[k] = p[k].m;
    });
    Object.keys(extra || {}).forEach(function (k) {
      mapas[k] = extra[k];
    });
    if (!Object.keys(mapas).length) {
      escribirPendiente({});
      return Promise.resolve(false);
    }
    var carrito;
    return jsonReintento(rutas().cart)
      .then(function (cart) {
        carrito = cart;
        return ajustarCodigos(cart, mapas);
      })
      .then(function (r) {
        borrarPendiente(p, r || carrito);
        return !!r;
      });
  }

  /* Pendiente de hace pocos segundos y sin el producto aún en el carrito: el agregado puede estar terminando. */
  var RECIENTE = 15000;
  function hayPendienteReciente() {
    var p = leerPendiente();
    var ahora = Date.now();
    return Object.keys(p).some(function (k) {
      return p[k] && ahora - p[k].t < RECIENTE;
    });
  }

  /* Aplica el pendiente en la cola. Si sigue pendiente y es reciente, reintenta cada segundo (hasta 6 veces).
     La promesa termina cuando ya no hay nada que esperar. */
  function aplicarPendienteEnCola(intento) {
    intento = typeof intento === 'number' ? intento : 0;
    if (!hayPendiente()) return Promise.resolve(false);
    return enCola(function () {
      return aplicarPendiente(null);
    })
      .catch(function () {
        return false;
      })
      .then(function (cambio) {
        if (cambio) refrescarCarrito();
        if (intento >= 6 || !hayPendienteReciente()) return cambio;
        return new Promise(function (ok) {
          setTimeout(ok, 1000);
        }).then(function () {
          return aplicarPendienteEnCola(intento + 1);
        });
      });
  }

  /* Agrega el regalo si el carrito tiene al menos `desde` unidades del producto y aún no lo tiene. */
  function asegurarRegalo(regaloId, productoId, desde, etiqueta) {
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
      if (etiqueta) props[PROP_OFERTA] = etiqueta;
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
        var complementos = [];
        cart.items.forEach(function (it) {
          var p = it.properties || {};
          if (p[PROP_REGALO]) regalos.push(it);
          else if (p._sq_bundle) complementos.push(it);
          else unidades[it.product_id] = (unidades[it.product_id] || 0) + it.quantity;
        });
        var cambios = [];
        /* Complemento de "lleva también" sin su producto principal: sale (sin X no hay descuento).
           Su cantidad no se toca: si el cliente sube a 2, lo eligió él. */
        complementos.forEach(function (it) {
          if (!unidades[it.properties._sq_bundle]) cambios.push({ id: it.key, quantity: 0 });
        });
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
          }, Promise.resolve(cart))
          .then(function (ultimo) {
            /* change.js devuelve el carrito: con él se ajustan los códigos sin otra lectura. */
            return ajustarCodigos(ultimo, null).then(function (codigos) {
              return cambios.length > 0 || !!codigos;
            });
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
              /* Siempre que haya regalo: asegurarRegalo mira el carrito, así que también entra si el
                 cliente llega a 3 en varias veces (2 y después 1). */
              self.pendienteRegalo = !!self.dataset.regalo;
              self.pendienteCodigos = !!self.mapaCodigos();
              if (self.pendienteCodigos) {
                var extra = {};
                extra[self.dataset.producto] = self.mapaCodigos();
                guardarPendiente(extra);
              }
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
          /* Agregado desde otro formulario (tarjeta, recomendados): igual se revisan regalo y código. */
          if (!self.pendienteRegalo && !self.pendienteCodigos) return void enCola(revisarRegalos);
          var conRegalo = self.pendienteRegalo;
          self.pendienteRegalo = false;
          self.pendienteCodigos = false;
          enCola(function () {
            var paso = conRegalo
              ? asegurarRegalo(self.dataset.regalo, self.dataset.producto, self.desde(), self.dataset.regaloEtiqueta)
              : Promise.resolve(false);
            return paso.then(function (agregado) {
              return self.ponerCodigos().then(function (codigos) {
                return agregado || codigos;
              });
            });
          }).then(function (cambio) {
            if (cambio) refrescarCarrito();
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

    /* "2:PRUEBA2X,3:PRUEBA3X" si los niveles están vinculados a códigos (lo escribe el Liquid); si no, ''. */
    mapaCodigos() {
      var el = this.querySelector('[data-sq-codigos]');
      return el ? el.getAttribute('data-sq-codigos').replace(/,+$/, '') : '';
    }

    /* Guarda el mapa en el carrito y deja puesto el código que corresponde a las unidades. */
    ponerCodigos() {
      var mapa = this.mapaCodigos();
      if (!mapa) return Promise.resolve(false);
      var extra = {};
      extra[this.dataset.producto] = mapa;
      return aplicarPendiente(extra).catch(function () {
        return false;
      });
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
        /* Extra del nivel 3: su precio no cambia con la variante de la crema. */
        var extra = parseInt(r.getAttribute('data-extra') || '0', 10);
        var extraLista = parseInt(r.getAttribute('data-extra-lista') || '0', 10);
        var total = precio * n - descuentoNivel(r, precio, n) + extra;
        var sinDesc = precio * n + extraLista;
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
        if (ah) ah.textContent = (ah.getAttribute('data-texto') || 'Ahorras {ahorro}').replace('{ahorro}', fmt(ahorro));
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
      /* "Comprar ahora" va directo al pago sin pasar por el carrito: no entraría el regalo ni el código
         del nivel (el pago saldría sin el descuento que muestra la cinta). Con código se oculta siempre. */
      if (this.form) {
        var u = this.unidades();
        var conRegalo = this.dataset.ocultarComprarAhora === 'true' && !!this.dataset.regalo && u >= this.desde();
        var conCodigo = niveles(this.mapaCodigos()).some(function (nv) {
          return u >= nv.min;
        });
        this.form.classList.toggle('sq-of-sin-comprar-ahora', conRegalo || conCodigo);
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
          return asegurarRegalo(
            self.dataset.regalo,
            self.dataset.producto,
            self.desde(),
            self.dataset.regaloEtiqueta
          ).catch(function () {});
        })
        .then(function () {
          return self.ponerCodigos();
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

  /* <sq-bundle>: "lleva también" otro producto. Con la casilla marcada, cuando el formulario del tema
     agrega el producto principal, entra 1 unidad del complemento con la propiedad _sq_bundle.
     El % lo cobra un descuento automático "Compra X, lleva Y"; aquí no se calcula el cobro. */
  class SqBundle extends HTMLElement {
    connectedCallback() {
      if (this.dataset.listo) return;
      this.dataset.listo = '1';
      this.form = this.dataset.form ? document.getElementById(this.dataset.form) : null;
      this.check = this.querySelector('.sq-bu__check');
      this.addEventListener('change', this.refrescar.bind(this));
      var self = this;
      if (this.form) {
        document.addEventListener(
          'submit',
          function (e) {
            if (e.target === self.form) self.pendiente = self.marcado();
          },
          true
        );
        document.addEventListener('cart:item-added', function () {
          if (!self.pendiente) return;
          self.pendiente = false;
          self.agregar();
        });
      }
      this.refrescar();
    }

    marcado() {
      return !!(this.check && this.check.checked);
    }

    variante() {
      var el = this.querySelector('.sq-bu__variante');
      return el ? el.value : '';
    }

    /* Agrega 1 complemento si el carrito todavía no tiene uno de esta oferta: el descuento
       "Compra X, lleva Y" cubre 1 unidad, y un segundo envío no debe sumar otro a precio completo. */
    agregar() {
      var id = Number(this.variante());
      if (!id) return Promise.resolve(false);
      var producto = String(this.dataset.producto);
      var codigo = this.dataset.codigo || '';
      var R = rutas();
      /* Con código: se guarda en el mapa del carrito y queda puesto mientras el complemento siga ahí. */
      var ponerCodigo = function () {
        if (!codigo) return Promise.resolve(false);
        var extra = {};
        extra['b:' + producto] = codigo;
        return json(R.cart).then(function (c) {
          return ajustarCodigos(c, extra);
        });
      };
      return enCola(function () {
        return json(R.cart).then(function (cart) {
          var ya = false;
          var principal = 0;
          cart.items.forEach(function (it) {
            var p = it.properties || {};
            if (p._sq_bundle === producto) ya = true;
            else if (!p._sq_regalo && String(it.product_id) === producto) principal += it.quantity;
          });
          /* Sin el producto principal en el carrito (su agregado falló y el evento vino de otro lado),
             el complemento no entra: sin X, el "Compra X, lleva Y" no se aplica. */
          if (principal < 1) return false;
          if (ya) {
            return ponerCodigo().then(function (c) {
              if (c) refrescarCarrito();
              return !!c;
            });
          }
          var props = {};
          props._sq_bundle = producto;
          return json(R.add, { items: [{ id: id, quantity: 1, properties: props }] })
            .then(function () {
              return ponerCodigo().catch(function () {});
            })
            .then(function () {
              refrescarCarrito();
              return true;
            });
        });
      }).catch(function () {
        return false;
      });
    }

    refrescar() {
      var v = this.variante();
      this.querySelectorAll('.sq-bu__precio').forEach(function (p) {
        p.hidden = p.getAttribute('data-variante') !== v;
      });
      var opt = this.querySelector('.sq-of__opt');
      if (opt) opt.classList.toggle('is-selected', this.marcado());
      if (this.form && this.dataset.ocultarComprarAhora === 'true') {
        this.form.classList.toggle('sq-bu-sin-comprar-ahora', this.marcado());
      }
    }
  }

  /* "Comprar ahora" (botón de pago dinámico de Shopify) arma un pago solo con lo de la página y deja fuera lo que
     ya estaba en el carrito (Rai, 2026-12-04: 3 cremas en el carrito + "Comprar ahora" con 1 = pago con 1).
     Se intercepta: lo de la página entra al carrito (con regalo, complemento y códigos, como "Agregar al carrito")
     y se va al pago con todo. Solo el botón sin marca: los de marca (Shop Pay, etc.) van en un iframe. */
  var comprando = false;
  function comprarAhora(form, boton) {
    if (comprando) return;
    comprando = true;
    boton.setAttribute('aria-disabled', 'true');
    boton.classList.add('loading');
    var R = rutas();
    var root = (window.Shopify && window.Shopify.routes && window.Shopify.routes.root) || '/';
    var id = form.getAttribute('id') || '';
    var of = id ? document.querySelector('sq-ofertas[data-form="' + id + '"]') : null;
    var bu = id ? document.querySelector('sq-bundle[data-form="' + id + '"]') : null;
    if (of && of.aplicar) of.aplicar();
    var datos = new FormData(form);
    if (!datos.get('quantity')) datos.set('quantity', '1');
    /* sq-attribution habilita al tocar este botón las propiedades de línea _sq_first/_sq_last/_sq_ga_cid, pensadas
       para el pago directo. Aquí se pasa por el carrito: con ellas la misma crema quedaría en otra línea (Rai,
       2026-12-04: 3 + 1 = dos líneas). Se sacan de la línea y van como atributos del carrito (__sq_*), que es
       donde las lee el pedido cuando se compra por el carrito. */
    var atributos = {};
    ['_sq_first', '_sq_last', '_sq_ga_cid'].forEach(function (k) {
      var v = datos.get('properties[' + k + ']');
      if (v) atributos['_' + k] = v;
      datos.delete('properties[' + k + ']');
    });
    /* Los 4 atributos (también el ID de sesión de GA4) desde sq-attribution, con el consentimiento de ahora. */
    if (typeof window.sqAtributosCarro === 'function') {
      try {
        atributos = window.sqAtributosCarro() || {};
      } catch (e) {}
    }
    fetch(R.add, { method: 'POST', body: datos, headers: { Accept: 'application/json' } })
      .then(function (r) {
        return r.json().then(function (d) {
          if (!r.ok) throw d;
          return d;
        });
      })
      .catch(function (err) {
        /* No entró (sin stock, etc.): no se va al pago con el carrito de antes; se avisa y se suelta el botón. */
        comprando = false;
        boton.removeAttribute('aria-disabled');
        boton.classList.remove('loading');
        window.alert((err && (err.description || err.message)) || 'No se pudo agregar al carrito.');
        throw { sqNoAgregado: true };
      })
      .then(function () {
        if (!Object.keys(atributos).length) return;
        return json(R.update, { attributes: atributos }).catch(function () {});
      })
      .then(function () {
        return enCola(function () {
          if (of && of.dataset.regalo) {
            return asegurarRegalo(of.dataset.regalo, of.dataset.producto, of.desde(), of.dataset.regaloEtiqueta).catch(
              function () {}
            );
          }
        });
      })
      .then(function () {
        if (bu && bu.marcado && bu.marcado()) return bu.agregar();
      })
      .then(function () {
        return enCola(function () {
          if (of && of.ponerCodigos) return of.ponerCodigos();
          /* Sin selector en la página: igual se ajustan los códigos con el mapa que ya guarda el carrito. */
          return json(R.cart).then(function (c) {
            return ajustarCodigos(c, null);
          });
        });
      })
      .then(
        function () {
          window.location.href = root + 'checkout';
        },
        function (err) {
          /* Lo de la página ya entró: un fallo del regalo o de los códigos no frena el pago. */
          if (!(err && err.sqNoAgregado)) window.location.href = root + 'checkout';
        }
      );
  }

  document.addEventListener(
    'click',
    function (e) {
      var boton =
        e.target.closest &&
        e.target.closest('.shopify-payment-button__button--unbranded, .shopify-payment-button button');
      if (!boton) return;
      var form = boton.closest('form');
      if (!form || !/\/cart\/add/.test(form.getAttribute('action') || '')) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      comprarAhora(form, boton);
    },
    true
  );

  window.SqOfertas = { revisarRegalos: revisarRegalos };
  if (!customElements.get('sq-ofertas')) customElements.define('sq-ofertas', SqOfertas);
  if (!customElements.get('sq-bundle')) customElements.define('sq-bundle', SqBundle);

  document.addEventListener('line-item:change:end', revisarRegalos);
  /* Revisión de la rama (2026-12-04): un agregado fuera de la ficha (colección, tarjetas, recomendados) no
     reajustaba el código por cantidad. En la ficha lo maneja SqOfertas (arriba). */
  document.addEventListener('cart:item-added', function () {
    if (!document.querySelector('sq-ofertas[data-modo="ficha"]')) enCola(revisarRegalos);
  });
  /* Mapa pendiente de otra página: se pone al cargar, al volver con "atrás" (la página sale de la caché sin
     recargar) y al abrir el carrito lateral. */
  aplicarPendienteEnCola();
  window.addEventListener('pageshow', function (e) {
    if (e.persisted) aplicarPendienteEnCola();
  });
  document.addEventListener('cart-drawer:open', function () {
    aplicarPendienteEnCola();
  });
  if (/\/cart\/?$/.test(window.location.pathname)) enCola(revisarRegalos);

  /* "Pagar" (carrito lateral y página del carrito) espera a que el código quede puesto, con un tope: pasado el
     tope se va al pago igual, para no dejar a nadie sin poder pagar. */
  var TOPE_PAGO = 5000;
  document.addEventListener(
    'submit',
    function (e) {
      var form = e.target;
      if (!form || form.dataset.sqPagoListo) return;
      var boton = e.submitter || (form.querySelector && form.querySelector('[name="checkout"]'));
      if (!boton || boton.name !== 'checkout') return;
      if (!enCurso && !hayPendiente()) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      boton.classList.add('loading');
      boton.setAttribute('aria-disabled', 'true');
      var listo = false;
      var seguir = function () {
        if (listo) return;
        listo = true;
        form.dataset.sqPagoListo = '1';
        var h = document.createElement('input');
        h.type = 'hidden';
        h.name = 'checkout';
        h.value = boton.value || '1';
        form.appendChild(h);
        HTMLFormElement.prototype.submit.call(form);
      };
      setTimeout(seguir, TOPE_PAGO);
      aplicarPendienteEnCola().then(function () {
        return cola;
      }).then(seguir, seguir);
    },
    true
  );
})();
