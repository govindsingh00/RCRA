/* Dependency graph rendering with vis-network (bundled locally). */
(function () {
  "use strict";
  const container = document.getElementById("dependency-graph");
  const dataEl = document.getElementById("graph-data");
  if (!container || !dataEl || typeof vis === "undefined") return;
  const data = JSON.parse(dataEl.textContent);
  if (!data.nodes || !data.nodes.length) {
    container.innerHTML = '<p class="p-6 text-center text-sm text-slate-400">No relationships to display.</p>';
    return;
  }
  const groups = {
    technology: { color: { background: "#f43f5e", border: "#fb7185" }, shape: "diamond", size: 22 },
    package: { color: { background: "#8b5cf6", border: "#c4b5fd" }, shape: "hexagon", size: 16 },
    newpackage: { color: { background: "#10b981", border: "#6ee7b7" }, shape: "hexagon", size: 16 },
    manifest: { color: { background: "#0ea5e9", border: "#7dd3fc" }, shape: "box", font: { color: "#0b1230" } },
    backend: { color: { background: "#f97316", border: "#fdba74" }, shape: "dot" },
    frontend: { color: { background: "#3b82f6", border: "#93c5fd" }, shape: "dot" },
    test: { color: { background: "#eab308", border: "#fde047" }, shape: "triangle", size: 12 },
    related: { color: { background: "#475569", border: "#94a3b8" }, shape: "dot", size: 8 },
  };
  const nodes = new vis.DataSet(data.nodes.map((n) => ({ ...n, title: n.title || n.label, size: n.score != null ? 8 + n.score / 6 : undefined })));
  const edges = new vis.DataSet(
    data.edges.map((e, i) => ({
      id: i, from: e.from, to: e.to, title: e.title || e.label || "", arrows: "to",
      dashes: e.detection === "inferred",
      color: { color: e.detection === "inferred" ? "#a78bfa" : "#64748b", highlight: "#e0e7ff" },
    }))
  );
  const network = new vis.Network(container, { nodes, edges }, {
    groups,
    nodes: { font: { color: "#e2e8f0", size: 12, face: "Segoe UI" }, borderWidth: 2 },
    edges: { smooth: { type: "dynamic" }, width: 1.2, arrows: { to: { scaleFactor: 0.5 } } },
    physics: { stabilization: { iterations: 250 }, barnesHut: { gravitationalConstant: -6000, springLength: 140 } },
    interaction: { hover: true, tooltipDelay: 120, navigationButtons: false, keyboard: true },
  });
  network.once("stabilizationIterationsDone", () => network.setOptions({ physics: false }));
  const info = document.getElementById("graph-selection");
  network.on("click", (params) => {
    if (!info) return;
    if (params.nodes.length) {
      const n = nodes.get(params.nodes[0]);
      const connected = network.getConnectedNodes(n.id).map((id) => nodes.get(id).label);
      info.textContent = `${n.label}${n.score != null ? " — impact " + n.score : ""} · connected to: ${connected.join(", ") || "none"}`;
    } else info.textContent = "Click a node to see its connections.";
  });
  const fit = document.getElementById("graph-fit");
  if (fit) fit.addEventListener("click", () => network.fit({ animation: true }));
  const phys = document.getElementById("graph-physics");
  if (phys) {
    let on = false;
    phys.addEventListener("click", () => { on = !on; network.setOptions({ physics: on }); phys.textContent = on ? "Freeze layout" : "Re-arrange"; });
  }
})();
