import { node, t } from "./ui.js";

// Display the API's values. Financial decisions and ledger calculations stay in Python.
export function lineChart(series, title, unit = t("元", "CNY"), bounds = {}) {
  const root = node("div", "chart");
  const days = [
    ...new Set(series.flatMap((s) => s.points.map((p) => p.day))),
  ].sort();
  if (!days.length) {
    root.append(node("p", "empty", t("暂无曲线数据", "No chart data")));
    return root;
  }
  const colors = ["#bb8538", "#3478d4", "#9776b8", "#8996a6", "#399b89"];
  series.forEach((s, i) => {
    s.color ||= colors[i % colors.length];
  });
  const values = series.flatMap((s) => s.points.map((p) => p.value));
  let low = Math.min(...values),
    high = Math.max(...values);
  const pad = (high - low) * 0.12 || Math.max(Math.abs(high) * 0.0005, 1);
  low -= pad;
  high += pad;
  if (bounds.max !== undefined) high = Math.min(high, bounds.max);
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", title);
  svg.setAttribute("tabindex", "0");
  const tooltip = node("div", "chart-tooltip");
  tooltip.hidden = true;
  const legend = node("div", "chart-legend");
  for (const item of series) {
    const entry = node("span");
    const dot = node("i", "legend-dot");
    dot.style.background = item.color;
    entry.append(dot, document.createTextNode(item.name));
    legend.append(entry);
  }
  let width = 800,
    cursor,
    focused = 0;
  const x = (index) =>
    65 + (index / Math.max(days.length - 1, 1)) * (width - 85);
  const y = (value) => 230 - ((value - low) / (high - low)) * 205;
  function shape(tag, attributes, text) {
    const element = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [key, value] of Object.entries(attributes))
      element.setAttribute(key, value);
    if (text !== undefined) element.textContent = text;
    svg.append(element);
    return element;
  }
  function draw(actualWidth) {
    width = Math.max(250, actualWidth);
    svg.setAttribute("viewBox", `0 0 ${width} 285`);
    svg.replaceChildren();
    for (let index = 0; index < 5; index++) {
      const value = low + ((high - low) * index) / 4;
      shape("line", {
        x1: 65,
        x2: width - 20,
        y1: y(value),
        y2: y(value),
        class: "grid-line",
      });
      shape(
        "text",
        { x: 55, y: y(value) + 4, "text-anchor": "end" },
        value.toLocaleString("en-US", {
          maximumFractionDigits:
            unit === "%"
              ? 3
              : Math.min(
                  4,
                  Math.max(0, Math.ceil(-Math.log10((high - low) / 4)) + 1),
                ),
        }),
      );
    }
    shape("text", { x: 65, y: 13 }, `${title} (${unit})`);
    const tickStep = Math.max(
      1,
      Math.ceil(days.length / Math.max(2, Math.floor(width / 85))),
    );
    days.forEach((day, index) => {
      if (index % tickStep === 0 || index === days.length - 1) {
        // Keep the last date; omit a nearby preceding tick when the two would overlap.
        if (
          index !== days.length - 1 &&
          index > 0 &&
          days.length - 1 - index < tickStep / 2
        )
          return;
        shape(
          "text",
          { x: x(index), y: 255, "text-anchor": "middle" },
          day.slice(5),
        );
      }
    });
    for (const item of series) {
      const path = item.points
        .map(
          (point, index) =>
            `${index ? "L" : "M"}${x(days.indexOf(point.day))},${y(point.value)}`,
        )
        .join(" ");
      shape("path", { d: path, stroke: item.color, class: "series-line" });
      for (const point of item.points.filter(
        (point) => point.fill || item.points.length === 1,
      )) {
        shape("circle", {
          cx: x(days.indexOf(point.day)),
          cy: y(point.value),
          r: 4,
          fill: item.color,
        });
      }
    }
    cursor = shape("line", {
      x1: 65,
      x2: 65,
      y1: 25,
      y2: 230,
      stroke: "var(--muted)",
      "stroke-dasharray": "3 4",
      opacity: 0,
    });
  }
  function show(index) {
    cursor.setAttribute("x1", x(index));
    cursor.setAttribute("x2", x(index));
    cursor.setAttribute("opacity", 1);
    tooltip.replaceChildren(node("strong", "", days[index]));
    for (const item of series) {
      const point = item.points.find((point) => point.day === days[index]);
      if (point)
        tooltip.append(
          node(
            "div",
            "",
            `${item.name}: ${point.value.toLocaleString("en-US", { maximumFractionDigits: 3 })} ${unit}`,
          ),
        );
    }
    tooltip.hidden = false;
    tooltip.style.left = `${Math.max(0, Math.min(width - 210, x(index)))}px`;
    tooltip.style.top = "35px";
  }
  svg.addEventListener("pointermove", (event) => {
    const offset = event.clientX - svg.getBoundingClientRect().left;
    show(
      Math.max(
        0,
        Math.min(
          days.length - 1,
          Math.round(((offset - 65) / (width - 85)) * (days.length - 1)),
        ),
      ),
    );
  });
  svg.addEventListener("pointerleave", () => {
    tooltip.hidden = true;
    cursor.setAttribute("opacity", 0);
  });
  svg.addEventListener("keydown", (event) => {
    if (!["ArrowLeft", "ArrowRight"].includes(event.key)) return;
    event.preventDefault();
    focused = Math.max(
      0,
      Math.min(
        days.length - 1,
        focused + (event.key === "ArrowRight" ? 1 : -1),
      ),
    );
    show(focused);
  });
  // Recompute geometry, rather than shrinking all labels to unreadable sizes on phones.
  const observer = new ResizeObserver((entries) => {
    if (!root.isConnected) {
      observer.disconnect();
      return;
    }
    const actualWidth = entries[0].contentRect.width;
    if (actualWidth > 0) draw(actualWidth);
  });
  root.append(svg, tooltip, legend);
  draw(800);
  observer.observe(root);
  return root;
}
