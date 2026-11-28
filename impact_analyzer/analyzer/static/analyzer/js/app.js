/* Small progressive-enhancement helpers. Every control works without a framework. */
(function () {
  "use strict";
  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));

  // Mobile navigation toggle
  $$("[data-toggle-target]").forEach((btn) =>
    btn.addEventListener("click", () => {
      const target = $(btn.dataset.toggleTarget);
      if (target) { target.classList.toggle("hidden"); target.classList.toggle("flex"); }
    })
  );

  // Dismissible messages
  $$("[data-dismiss]").forEach((btn) => btn.addEventListener("click", () => btn.closest("[data-dismissible]").remove()));

  // Confirm before destructive forms
  $$("form[data-confirm]").forEach((form) =>
    form.addEventListener("submit", (e) => { if (!window.confirm(form.dataset.confirm)) e.preventDefault(); })
  );

  // Analysis form helpers
  const form = $("#analysis-form");
  if (form) {
    const url = $("#id_repository_url"), oldReq = $("#id_old_requirement"), newReq = $("#id_new_requirement");
    $$("[data-example-old]").forEach((btn) =>
      btn.addEventListener("click", () => { oldReq.value = btn.dataset.exampleOld; newReq.value = btn.dataset.exampleNew; newReq.focus(); })
    );
    $$("[data-fill-demo]").forEach((btn) => btn.addEventListener("click", () => { url.value = btn.dataset.fillDemo; oldReq.focus(); }));
    $$("[data-clear-form]").forEach((btn) =>
      btn.addEventListener("click", () => { [url, oldReq, newReq].forEach((f) => (f.value = "")); url.focus(); })
    );
    form.addEventListener("submit", (e) => {
      const errors = [];
      if (!url.value.trim()) errors.push("GitHub Repository URL is required.");
      if (!oldReq.value.trim()) errors.push("Old Requirement cannot be empty.");
      if (!newReq.value.trim()) errors.push("New Requirement cannot be empty.");
      if (errors.length) { e.preventDefault(); window.alert(errors.join("\n")); return; }
      const submit = $("button[type=submit]", form);
      submit.disabled = true;
      submit.textContent = submit.dataset.loadingText || "Working…";
    });
  }

  // Progress polling
  const progress = $("#progress-root");
  if (progress) {
    const items = $$("[data-stage-index]", progress);
    const render = (data) => {
      $("#progress-bar").style.width = data.percent + "%";
      $("#progress-percent").textContent = data.percent + "%";
      if (data.detail) $("#progress-detail").textContent = data.detail;
      items.forEach((li) => {
        const i = Number(li.dataset.stageIndex), icon = $(".stage-icon", li), name = $(".stage-name", li);
        const done = i < data.stage || data.status === "completed", active = i === data.stage && data.status === "running";
        icon.className = "stage-icon grid h-6 w-6 place-items-center rounded-full text-xs " +
          (done ? "bg-emerald-500 text-white" : active ? "border-2 border-indigo-400 text-indigo-200 animate-pulse" : "border border-white/15 text-slate-500");
        icon.textContent = done ? "✓" : String(i + 1);
        name.className = "stage-name " + (done ? "text-slate-200" : active ? "text-white font-medium" : "text-slate-400");
      });
    };
    let failures = 0;
    const poll = () => {
      fetch(progress.dataset.statusUrl, { headers: { Accept: "application/json" }, cache: "no-store" })
        .then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); })
        .then((data) => {
          failures = 0;
          render(data);
          if (data.status === "completed") { window.location.href = data.result_url; return; }
          if (data.status === "failed") {
            $("#progress-error-title").textContent = data.error_title || "Analysis failed";
            $("#progress-error-message").textContent = data.error_message;
            $("#progress-error").classList.remove("hidden");
            return;
          }
          setTimeout(poll, 1200);
        })
        .catch(() => {
          failures += 1;
          if (failures > 10) { $("#progress-detail").textContent = "Lost contact with the server. Refresh the page to continue."; return; }
          setTimeout(poll, 2500);
        });
    };
    poll();
  }

  // Tabs
  $$("[data-tabs]").forEach((group) => {
    const buttons = $$("[data-tab]", group);
    buttons.forEach((btn) =>
      btn.addEventListener("click", () => {
        buttons.forEach((b) => b.classList.toggle("tab-btn-active", b === btn));
        $$(group.dataset.tabs).forEach((panel) => panel.classList.toggle("hidden", panel.id !== btn.dataset.tab));
      })
    );
  });

  // Client-side table filter
  $$("[data-filter-table]").forEach((input) => {
    const table = $(input.dataset.filterTable);
    const levelSelect = input.dataset.levelSelect ? $(input.dataset.levelSelect) : null;
    const apply = () => {
      const q = input.value.toLowerCase(), level = levelSelect ? levelSelect.value : "";
      let shown = 0;
      $$("tbody tr[data-row]", table).forEach((tr) => {
        const ok = tr.textContent.toLowerCase().includes(q) && (!level || tr.dataset.level === level);
        tr.classList.toggle("hidden", !ok);
        if (ok) shown += 1;
      });
      const counter = $(input.dataset.counter || "#none");
      if (counter) counter.textContent = shown;
    };
    input.addEventListener("input", apply);
    if (levelSelect) levelSelect.addEventListener("change", apply);
  });

  // Expandable rows
  $$("[data-expand]").forEach((btn) =>
    btn.addEventListener("click", () => {
      const row = $(btn.dataset.expand);
      row.classList.toggle("hidden");
      btn.textContent = row.classList.contains("hidden") ? "Details" : "Hide";
    })
  );

  // History comparison
  const compareBtn = $("#compare-btn");
  if (compareBtn) {
    const update = () => {
      const checked = $$(".compare-check:checked");
      compareBtn.disabled = checked.length !== 2;
      compareBtn.textContent = `Compare selected (${checked.length}/2)`;
    };
    $$(".compare-check").forEach((c) =>
      c.addEventListener("change", () => {
        if ($$(".compare-check:checked").length > 2) c.checked = false;
        update();
      })
    );
  }

  // Ollama status on the settings page
  const aiBox = $("#ai-status");
  if (aiBox) {
    const check = () => {
      $("#ai-status-text").textContent = "Checking…";
      fetch(aiBox.dataset.url, { cache: "no-store" })
        .then((r) => r.json())
        .then((d) => {
          const ok = d.available && d.model_available;
          $("#ai-status-dot").className = "mt-1 h-3 w-3 flex-none rounded-full " + (ok ? "bg-emerald-400" : d.available ? "bg-amber-400" : "bg-rose-400");
          $("#ai-status-text").textContent = d.message;
          $("#ai-status-models").textContent = d.models && d.models.length ? "Installed models: " + d.models.join(", ") : "";
        })
        .catch(() => { $("#ai-status-text").textContent = "Could not check Ollama status."; });
    };
    $("#ai-status-refresh").addEventListener("click", check);
    check();
  }

  // Print / export
  $$("[data-print]").forEach((btn) => btn.addEventListener("click", () => window.print()));

  // ---------- Motion: header, page transitions, scroll reveals ----------
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const header = $("#site-header");
  const onScroll = () => header && header.classList.toggle("is-scrolled", window.scrollY > 10);
  window.addEventListener("scroll", onScroll, { passive: true });
  onScroll();

  // Fade the page out before navigating to another internal page.
  document.addEventListener("click", (e) => {
    const a = e.target.closest("a[href]");
    if (!a || reduceMotion || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    const url = new URL(a.href, location.href);
    if (a.target || a.hasAttribute("download") || url.origin !== location.origin || url.pathname.startsWith("/admin")) return;
    if (url.pathname === location.pathname && url.hash) return;
    e.preventDefault();
    document.body.classList.add("page-leave");
    setTimeout(() => { location.href = url.href; }, 220);
  });
  window.addEventListener("pageshow", () => document.body.classList.remove("page-leave"));

  const animateCount = (el) => {
    const target = parseFloat(el.dataset.count) || 0;
    const suffix = el.dataset.suffix || "";
    const start = performance.now(), dur = 1600;
    const step = (now) => {
      const t = Math.min(1, (now - start) / dur), eased = 1 - Math.pow(1 - t, 3);
      el.textContent = Math.round(target * eased).toLocaleString() + suffix;
      if (t < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  };
  const activate = (el) => {
    el.classList.add("is-visible");
    $$("[data-count]", el).concat(el.matches("[data-count]") ? [el] : []).forEach(animateCount);
    $$("[data-width]", el).forEach((b) => { b.style.width = b.dataset.width + "%"; });
    $$("[data-gauge]", el).forEach((g) => { g.style.strokeDashoffset = 326.7 * (1 - g.dataset.gauge / 100); });
  };
  const revealTargets = $$(".reveal, [data-animate]");
  if ("IntersectionObserver" in window && !reduceMotion) {
    const io = new IntersectionObserver((entries) => entries.forEach((en) => {
      if (en.isIntersecting) { activate(en.target); io.unobserve(en.target); }
    }), { threshold: 0.15, rootMargin: "0px 0px -40px 0px" });
    revealTargets.forEach((el) => io.observe(el));
  } else {
    revealTargets.forEach(activate);
  }

  // Cursor-following glow on cards.
  $$(".glow-card").forEach((card) => card.addEventListener("mousemove", (e) => {
    const r = card.getBoundingClientRect();
    card.style.setProperty("--mx", e.clientX - r.left + "px");
    card.style.setProperty("--my", e.clientY - r.top + "px");
  }));

  // Typing effect cycling through example requirement changes.
  $$("[data-typing]").forEach((el) => {
    let phrases;
    try { phrases = JSON.parse(el.dataset.typing); } catch (err) { return; }
    if (!phrases.length) return;
    if (reduceMotion) { el.textContent = phrases[0]; return; }
    let i = 0, pos = 0, deleting = false;
    const tick = () => {
      const word = phrases[i];
      pos += deleting ? -1 : 1;
      el.textContent = word.slice(0, pos);
      let delay = deleting ? 28 : 55;
      if (!deleting && pos === word.length) { deleting = true; delay = 1800; }
      else if (deleting && pos === 0) { deleting = false; i = (i + 1) % phrases.length; delay = 350; }
      setTimeout(tick, delay);
    };
    tick();
  });

  // Hero scanner: highlight files one by one, then restart.
  $$("[data-scanner]").forEach((box) => {
    const rows = $$("[data-scan]", box);
    const counter = $("[data-scan-counter]", box);
    let n = 0;
    const run = () => {
      if (n === 0) rows.forEach((r) => r.classList.remove("is-hit", "is-warm"));
      if (n < rows.length) {
        const r = rows[n];
        if (r.dataset.scan === "hit") r.classList.add("is-hit");
        if (r.dataset.scan === "warm") r.classList.add("is-warm");
        n += 1;
        if (counter) counter.textContent = rows.slice(0, n).filter((x) => x.dataset.scan !== "none").length;
        setTimeout(run, 650);
      } else { n = 0; setTimeout(run, 2600); }
    };
    if (!reduceMotion) run(); else rows.forEach((r) => r.dataset.scan !== "none" && r.classList.add(r.dataset.scan === "hit" ? "is-hit" : "is-warm"));
  });

  // Timeline line fills while scrolling through the section.
  $$("[data-timeline]").forEach((tl) => {
    const line = $(".timeline-progress", tl);
    const update = () => {
      const r = tl.getBoundingClientRect(), vh = window.innerHeight;
      const p = Math.min(1, Math.max(0, (vh * 0.6 - r.top) / r.height));
      if (line) line.style.setProperty("--progress", p.toFixed(3));
    };
    window.addEventListener("scroll", update, { passive: true });
    update();
  });

  // Example walkthrough tabs on the landing page.
  $$("[data-example-tabs]").forEach((wrap) => {
    const btns = $$("[data-example]", wrap), panes = $$("[data-example-pane]", wrap);
    btns.forEach((b) => b.addEventListener("click", () => {
      btns.forEach((x) => x.classList.toggle("tab-btn-active", x === b));
      panes.forEach((p) => {
        const show = p.dataset.examplePane === b.dataset.example;
        p.classList.toggle("hidden", !show);
        if (show) $$("[data-width]", p).forEach((bar) => { bar.style.width = "0"; requestAnimationFrame(() => requestAnimationFrame(() => { bar.style.width = bar.dataset.width + "%"; })); });
      });
    }));
  });
})();
