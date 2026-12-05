/**
 * RESTRO CHAUPATI — Customer Experience Script
 * Handles cinematic welcome overlay, filtering, item detail sheet & table-scoped cart.
 */
(function () {
  "use strict";

  const root = document.getElementById("customer-app");
  const tableCode = root ? root.dataset.tableCode || "" : "";
  const cartStorageKey = tableCode ? `rc_cart_${tableCode}` : "rc_cart_guest";

  // --------------------------------------------------------------------------
  // 1. Cinematic Welcome Overlay
  // --------------------------------------------------------------------------
  const welcomeOverlay = document.getElementById("welcome-overlay");
  const skipBtn = document.getElementById("skip-welcome-btn");
  const replayBtn = document.getElementById("replay-welcome-btn");
  const canvas = document.getElementById("welcome-canvas");
  let autoHideTimer = null;
  let rafId = null;

  function dismissWelcome() {
    if (!welcomeOverlay || welcomeOverlay.classList.contains("is-hidden")) return;
    welcomeOverlay.classList.add("is-hidden");
    welcomeOverlay.setAttribute("aria-hidden", "true");
    if (autoHideTimer) {
      clearTimeout(autoHideTimer);
      autoHideTimer = null;
    }
    if (rafId) {
      cancelAnimationFrame(rafId);
      rafId = null;
    }
  }

  function startEmberParticles() {
    if (!canvas) return;
    const prefersReduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (prefersReduced) return;

    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const resize = () => {
      canvas.width = window.innerWidth;
      canvas.height = window.innerHeight;
    };
    resize();
    window.addEventListener("resize", resize, { passive: true });

    const particles = Array.from({ length: 28 }, () => ({
      x: Math.random() * canvas.width,
      y: Math.random() * canvas.height,
      r: 1.2 + Math.random() * 2.4,
      vy: 0.3 + Math.random() * 0.7,
      vx: (Math.random() - 0.5) * 0.35,
      alpha: 0.25 + Math.random() * 0.55,
    }));

    const tick = () => {
      if (!welcomeOverlay || welcomeOverlay.classList.contains("is-hidden")) return;
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      for (const p of particles) {
        p.y -= p.vy;
        p.x += p.vx;
        if (p.y < -10) {
          p.y = canvas.height + 10;
          p.x = Math.random() * canvas.width;
        }
        ctx.beginPath();
        ctx.arc(p.x, p.y, p.r, 0, Math.PI * 2);
        ctx.fillStyle = `rgba(214, 168, 95, ${p.alpha})`;
        ctx.fill();
      }
      rafId = requestAnimationFrame(tick);
    };
    tick();
  }

  function showWelcome() {
    if (!welcomeOverlay) return;
    welcomeOverlay.classList.remove("is-hidden");
    welcomeOverlay.removeAttribute("aria-hidden");
    startEmberParticles();
    const prefersReduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const delayMs = prefersReduced ? 1800 : 2700;
    autoHideTimer = setTimeout(dismissWelcome, delayMs);
  }

  if (welcomeOverlay) {
    showWelcome();
    if (skipBtn) skipBtn.addEventListener("click", dismissWelcome);
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && !welcomeOverlay.classList.contains("is-hidden")) {
        dismissWelcome();
      }
    });
  }

  if (replayBtn && welcomeOverlay) {
    replayBtn.addEventListener("click", showWelcome);
  }

  // --------------------------------------------------------------------------
  // 2. Menu Search, Diet Filter & Category Chips
  // --------------------------------------------------------------------------
  const searchInput = document.getElementById("menu-search");
  const dietButtons = document.querySelectorAll("[data-diet-filter]");
  const categoryButtons = document.querySelectorAll("[data-category-filter]");
  const sections = document.querySelectorAll(".category-section");
  const emptyResults = document.getElementById("empty-filter-results");

  let activeDiet = "all";
  let activeCategory = "all";
  let searchQuery = "";

  function applyFilters() {
    if (!sections.length) return;
    let visibleCount = 0;

    sections.forEach((section) => {
      const catId = section.dataset.categoryId;
      const matchesCat = activeCategory === "all" || activeCategory === catId;
      let sectionHasVisible = false;

      const cards = section.querySelectorAll(".food-card");
      cards.forEach((card) => {
        const name = (card.dataset.name || "").toLowerCase();
        const desc = (card.dataset.description || "").toLowerCase();
        const foodType = (card.dataset.foodType || "").toLowerCase();

        const matchesSearch =
          !searchQuery || name.includes(searchQuery) || desc.includes(searchQuery);
        const matchesDiet =
          activeDiet === "all" ||
          (activeDiet === "veg" && (foodType === "veg" || foodType === "vegan")) ||
          foodType === activeDiet;

        const show = matchesCat && matchesSearch && matchesDiet;
        card.hidden = !show;
        if (show) {
          sectionHasVisible = true;
          visibleCount += 1;
        }
      });

      section.hidden = !sectionHasVisible;
    });

    if (emptyResults) {
      emptyResults.hidden = visibleCount > 0;
    }
  }

  if (searchInput) {
    searchInput.addEventListener("input", (e) => {
      searchQuery = e.target.value.trim().toLowerCase();
      applyFilters();
    });
  }

  dietButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      dietButtons.forEach((b) => b.classList.remove("is-active"));
      btn.classList.add("is-active");
      activeDiet = btn.dataset.dietFilter || "all";
      applyFilters();
    });
  });

  categoryButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      categoryButtons.forEach((b) => b.classList.remove("is-active"));
      btn.classList.add("is-active");
      activeCategory = btn.dataset.categoryFilter || "all";
      applyFilters();
    });
  });

  // --------------------------------------------------------------------------
  // 3. Cart State (table-scoped localStorage + UI sync)
  // --------------------------------------------------------------------------
  function loadCart() {
    try {
      const parsed = JSON.parse(localStorage.getItem(cartStorageKey) || "null");
      if (parsed && Array.isArray(parsed.items)) {
        return parsed;
      }
    } catch (_err) {
      // ignore corrupted storage
    }
    return { table_code: tableCode, items: [], special_notes: "" };
  }

  let cart = loadCart();

  function saveCart() {
    cart.table_code = tableCode;
    localStorage.setItem(cartStorageKey, JSON.stringify(cart));
    renderCartUI();
  }

  function formatINR(num) {
    return "₹" + Number(num || 0).toFixed(2);
  }

  function getItemQty(itemId) {
    return cart.items
      .filter((entry) => Number(entry.menu_item_id) === Number(itemId))
      .reduce((acc, entry) => acc + Number(entry.quantity || 0), 0);
  }

  function addToCart(itemObj, qty = 1, notes = "") {
    if (!itemObj || !itemObj.available) return;
    const cleanNotes = (notes || "").trim();
    const existing = cart.items.find(
      (entry) =>
        Number(entry.menu_item_id) === Number(itemObj.id) &&
        (entry.notes || "") === cleanNotes
    );
    if (existing) {
      existing.quantity = Math.min(25, existing.quantity + qty);
    } else {
      cart.items.push({
        menu_item_id: Number(itemObj.id),
        name: itemObj.name,
        price: Number(itemObj.price),
        food_type: itemObj.food_type,
        quantity: Math.max(1, Math.min(25, qty)),
        notes: cleanNotes,
      });
    }
    saveCart();
  }

  function updateCartLineQty(index, delta) {
    const entry = cart.items[index];
    if (!entry) return;
    entry.quantity += delta;
    if (entry.quantity <= 0) {
      cart.items.splice(index, 1);
    }
    saveCart();
  }

  function decrementLatestItem(itemId) {
    for (let i = cart.items.length - 1; i >= 0; i -= 1) {
      if (Number(cart.items[i].menu_item_id) === Number(itemId)) {
        updateCartLineQty(i, -1);
        return;
      }
    }
  }

  // Build item lookup from cards in DOM
  const catalog = {};
  document.querySelectorAll(".food-card").forEach((card) => {
    const id = Number(card.dataset.itemId);
    catalog[id] = {
      id,
      name: card.dataset.name || "",
      description: card.dataset.description || "",
      ingredients: card.dataset.ingredients || "",
      allergens: card.dataset.allergens || "",
      food_type: card.dataset.foodType || "Veg",
      price: Number(card.dataset.price || 0),
      image_path: card.dataset.image || "",
      category_name: card.dataset.categoryName || "",
      available: card.dataset.available === "1",
    };
  });

  function renderCartUI() {
    const totalCount = cart.items.reduce((acc, i) => acc + Number(i.quantity || 0), 0);
    const subtotal = cart.items.reduce(
      (acc, i) => acc + Number(i.price || 0) * Number(i.quantity || 0),
      0
    );

    const headerCount = document.getElementById("header-cart-count");
    if (headerCount) headerCount.textContent = String(totalCount);

    const stickyBar = document.getElementById("sticky-cart-bar");
    const stickySummary = document.getElementById("sticky-cart-summary");
    if (stickyBar && stickySummary) {
      stickyBar.hidden = totalCount === 0;
      stickySummary.textContent = `${totalCount} item${totalCount === 1 ? "" : "s"} • ${formatINR(subtotal)}`;
    }

    // Update card-level Add / Stepper buttons
    document.querySelectorAll(".food-card").forEach((card) => {
      const id = Number(card.dataset.itemId);
      const available = card.dataset.available === "1";
      const slot = card.querySelector("[data-card-action-slot]");
      if (!slot || !available) return;

      const qty = getItemQty(id);
      if (qty > 0) {
        slot.innerHTML = `
          <div class="qty-stepper" aria-label="Quantity for ${catalog[id].name}">
            <button type="button" data-card-dec="${id}" aria-label="Decrease quantity">−</button>
            <span>${qty}</span>
            <button type="button" data-card-inc="${id}" aria-label="Increase quantity">+</button>
          </div>
        `;
      } else {
        slot.innerHTML = `
          <button type="button" class="btn-add-item" data-card-add="${id}">+ Add</button>
        `;
      }
    });

    // Update cart drawer items
    const drawerList = document.getElementById("cart-drawer-items");
    const drawerSubtotal = document.getElementById("cart-drawer-subtotal");
    const drawerSubmitBtn = document.getElementById("cart-drawer-review-btn");

    if (drawerSubtotal) drawerSubtotal.textContent = formatINR(subtotal);
    if (drawerSubmitBtn) drawerSubmitBtn.disabled = totalCount === 0;

    if (drawerList) {
      if (cart.items.length === 0) {
        drawerList.innerHTML = `
          <div class="empty-state">
            <p style="margin:0 0 0.4rem;font-weight:700;color:var(--cocoa);">Your table cart is empty</p>
            <p style="margin:0;font-size:0.85rem;">Tap <strong>+ Add</strong> on any available dish to begin your order.</p>
          </div>
        `;
      } else {
        drawerList.innerHTML = cart.items
          .map(
            (entry, idx) => `
          <div class="cart-line-card">
            <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:0.5rem;">
              <div>
                <div style="font-weight:700;color:var(--cocoa);">${escapeHtml(entry.name)}</div>
                <div style="font-size:0.78rem;color:var(--slate);">${escapeHtml(entry.food_type)} • ${formatINR(entry.price)} each</div>
                ${entry.notes ? `<div style="font-size:0.78rem;color:var(--terracotta);margin-top:0.2rem;">Note: ${escapeHtml(entry.notes)}</div>` : ""}
              </div>
              <div style="font-weight:800;color:var(--cocoa);font-variant-numeric:tabular-nums;">
                ${formatINR(entry.price * entry.quantity)}
              </div>
            </div>
            <div style="display:flex;justify-content:space-between;align-items:center;">
              <div class="qty-stepper">
                <button type="button" data-cart-dec="${idx}" aria-label="Decrease quantity">−</button>
                <span>${entry.quantity}</span>
                <button type="button" data-cart-inc="${idx}" aria-label="Increase quantity">+</button>
              </div>
              <button type="button" class="btn-cart-remove" data-cart-remove="${idx}">Remove</button>
            </div>
          </div>
        `
          )
          .join("");
      }
    }
  }

  function escapeHtml(text) {
    const div = document.createElement("div");
    div.textContent = text || "";
    return div.innerHTML;
  }

  // Event delegation for card & cart buttons
  document.addEventListener("click", (e) => {
    const addBtn = e.target.closest("[data-card-add]");
    if (addBtn) {
      const id = Number(addBtn.dataset.cardAdd);
      addToCart(catalog[id], 1);
      return;
    }
    const incBtn = e.target.closest("[data-card-inc]");
    if (incBtn) {
      const id = Number(incBtn.dataset.cardInc);
      addToCart(catalog[id], 1);
      return;
    }
    const decBtn = e.target.closest("[data-card-dec]");
    if (decBtn) {
      const id = Number(decBtn.dataset.cardDec);
      decrementLatestItem(id);
      return;
    }
    const detailBtn = e.target.closest("[data-open-detail]");
    if (detailBtn) {
      const id = Number(detailBtn.dataset.openDetail);
      openDetailModal(catalog[id]);
      return;
    }
    const cartInc = e.target.closest("[data-cart-inc]");
    if (cartInc) {
      updateCartLineQty(Number(cartInc.dataset.cartInc), 1);
      return;
    }
    const cartDec = e.target.closest("[data-cart-dec]");
    if (cartDec) {
      updateCartLineQty(Number(cartDec.dataset.cartDec), -1);
      return;
    }
    const cartRem = e.target.closest("[data-cart-remove]");
    if (cartRem) {
      cart.items.splice(Number(cartRem.dataset.cartRemove), 1);
      saveCart();
    }
  });

  // --------------------------------------------------------------------------
  // 4. Item Detail Modal
  // --------------------------------------------------------------------------
  const detailModal = document.getElementById("item-detail-modal");
  const detailClose = document.getElementById("close-detail-modal");
  const detailAddBtn = document.getElementById("detail-add-btn");
  const detailQtySpan = document.getElementById("detail-qty-value");
  const detailQtyDec = document.getElementById("detail-qty-dec");
  const detailQtyInc = document.getElementById("detail-qty-inc");
  const detailNotesInput = document.getElementById("detail-item-notes");

  let modalItem = null;
  let modalQty = 1;

  function openDetailModal(item) {
    if (!detailModal || !item) return;
    modalItem = item;
    modalQty = 1;
    if (detailQtySpan) detailQtySpan.textContent = "1";
    if (detailNotesInput) detailNotesInput.value = "";

    document.getElementById("detail-img").src = item.image_path || "/static/images/welcome-hero.jpg";
    document.getElementById("detail-img").alt = item.name;
    document.getElementById("detail-category").textContent = item.category_name;
    document.getElementById("detail-title").textContent = item.name;
    document.getElementById("detail-food-type").textContent = item.food_type;
    document.getElementById("detail-desc").textContent = item.description;
    document.getElementById("detail-ingredients").textContent =
      item.ingredients || "Freshly prepared with house spices.";

    const allergenBox = document.getElementById("detail-allergen-box");
    const allergenText = document.getElementById("detail-allergens");
    if (item.allergens) {
      allergenBox.hidden = false;
      allergenText.textContent = item.allergens;
    } else {
      allergenBox.hidden = true;
    }

    if (item.available) {
      detailAddBtn.disabled = false;
      detailAddBtn.textContent = `Add to Cart • ${formatINR(item.price)}`;
    } else {
      detailAddBtn.disabled = true;
      detailAddBtn.textContent = "Currently Unavailable (Sold Out)";
    }

    detailModal.hidden = false;
  }

  function closeDetailModal() {
    if (detailModal) detailModal.hidden = true;
  }

  if (detailClose) detailClose.addEventListener("click", closeDetailModal);
  if (detailModal) {
    detailModal.addEventListener("click", (e) => {
      if (e.target === detailModal) closeDetailModal();
    });
  }
  if (detailQtyDec) {
    detailQtyDec.addEventListener("click", () => {
      modalQty = Math.max(1, modalQty - 1);
      detailQtySpan.textContent = String(modalQty);
      if (modalItem && modalItem.available) {
        detailAddBtn.textContent = `Add to Cart • ${formatINR(modalItem.price * modalQty)}`;
      }
    });
  }
  if (detailQtyInc) {
    detailQtyInc.addEventListener("click", () => {
      modalQty = Math.min(25, modalQty + 1);
      detailQtySpan.textContent = String(modalQty);
      if (modalItem && modalItem.available) {
        detailAddBtn.textContent = `Add to Cart • ${formatINR(modalItem.price * modalQty)}`;
      }
    });
  }
  if (detailAddBtn) {
    detailAddBtn.addEventListener("click", () => {
      if (!modalItem || !modalItem.available) return;
      addToCart(modalItem, modalQty, detailNotesInput ? detailNotesInput.value : "");
      closeDetailModal();
    });
  }

  // --------------------------------------------------------------------------
  // 5. Cart Drawer Open/Close & Proceed to /cart
  // --------------------------------------------------------------------------
  const cartDrawer = document.getElementById("cart-drawer-backdrop");
  const openCartBtns = document.querySelectorAll("[data-open-cart]");
  const closeCartBtn = document.getElementById("close-cart-drawer");
  const cartOrderNotes = document.getElementById("cart-order-notes");
  const reviewBtn = document.getElementById("cart-drawer-review-btn");

  if (cartOrderNotes) {
    cartOrderNotes.value = cart.special_notes || "";
    cartOrderNotes.addEventListener("input", () => {
      cart.special_notes = cartOrderNotes.value;
      saveCart();
    });
  }

  function openCartDrawer() {
    if (!cartDrawer) return;
    cartDrawer.classList.add("is-open");
    cartDrawer.setAttribute("aria-hidden", "false");
    document.body.style.overflow = "hidden";
  }

  function closeCartDrawer() {
    if (!cartDrawer) return;
    cartDrawer.classList.remove("is-open");
    cartDrawer.setAttribute("aria-hidden", "true");
    document.body.style.overflow = "";
  }

  openCartBtns.forEach((btn) => {
    btn.addEventListener("click", openCartDrawer);
  });

  if (closeCartBtn && cartDrawer) {
    closeCartBtn.addEventListener("click", closeCartDrawer);
    cartDrawer.addEventListener("click", (e) => {
      if (e.target === cartDrawer) closeCartDrawer();
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && cartDrawer.classList.contains("is-open")) {
        closeCartDrawer();
      }
    });
  }

  if (reviewBtn) {
    reviewBtn.addEventListener("click", () => {
      if (!tableCode || cart.items.length === 0) return;
      // Navigate to dedicated /cart review page (wired in P2)
      window.location.href = `/cart?table=${encodeURIComponent(tableCode)}`;
    });
  }

  renderCartUI();
})();
