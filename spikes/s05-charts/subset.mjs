// Chart subset: a strict JSON Schema over a small part of the published grammar
// of the renderer (spec E7). Every object is closed (additionalProperties false);
// no data, no URLs, no expressions, no parameters or signals. The server attaches
// the data as inline values after the check.
const NAME = "^[A-Za-z_][A-Za-z0-9_]{0,63}$";
// Plain text: no markup, no address scheme, no expression braces.
const TEXT = { type: "string", maxLength: 120, pattern: "^(?!.*(<|>|://|\\{|\\}|javascript:|data:)).*$" };

const fieldDef = {
  type: "object",
  additionalProperties: false,
  required: ["type"],
  properties: {
    field: { type: "string", pattern: NAME },
    type: { enum: ["quantitative", "nominal", "ordinal", "temporal"] },
    aggregate: { enum: ["sum", "mean", "median", "min", "max", "count", "distinct"] },
    timeUnit: { enum: ["year", "quarter", "month", "yearmonth", "yearquarter", "week", "yearweek", "date", "day", "hours"] },
    bin: { oneOf: [{ type: "boolean" }, { type: "object", additionalProperties: false, properties: { maxbins: { type: "integer", minimum: 2, maximum: 100 } } }] },
    sort: { enum: ["ascending", "descending", "-x", "-y", "x", "y", null] },
    title: TEXT,
    stack: { enum: ["zero", "normalize", null] },
    scale: {
      type: "object",
      additionalProperties: false,
      properties: {
        zero: { type: "boolean" },
        type: { enum: ["linear", "log", "sqrt", "time", "band", "ordinal"] },
        scheme: { enum: ["blues", "greens", "oranges", "greys", "tableau10", "category10"] },
      },
    },
    axis: {
      type: "object",
      additionalProperties: false,
      properties: { title: TEXT, format: { type: "string", pattern: "^[0-9,.%sdfe$~+-]{0,12}$" }, labelAngle: { type: "number" } },
    },
    legend: { oneOf: [{ type: "null" }, { type: "object", additionalProperties: false, properties: { title: TEXT } }] },
  },
};

const channels = ["x", "y", "x2", "y2", "color", "size", "opacity", "column", "row", "detail"];
const encoding = {
  type: "object",
  additionalProperties: false,
  properties: Object.fromEntries([
    ...channels.map((c) => [c, fieldDef]),
    ["tooltip", { type: "array", maxItems: 6, items: fieldDef }],
  ]),
};

const markType = { enum: ["bar", "line", "area", "point", "boxplot", "rect", "tick"] };

const predicate = {
  type: "object",
  additionalProperties: false,
  required: ["field"],
  properties: {
    field: { type: "string", pattern: NAME },
    equal: { type: ["string", "number", "boolean"] },
    oneOf: { type: "array", maxItems: 50, items: { type: ["string", "number"] } },
    range: { type: "array", minItems: 2, maxItems: 2, items: { type: ["number", "string"] } },
    lt: { type: ["number", "string"] },
    gt: { type: ["number", "string"] },
    lte: { type: ["number", "string"] },
    gte: { type: ["number", "string"] },
  },
};

export const SCHEMA = {
  $schema: "https://json-schema.org/draft/2020-12/schema",
  $id: "urn:papaia:data:chart-subset:v0",
  type: "object",
  additionalProperties: false,
  required: ["mark", "encoding"],
  properties: {
    title: TEXT,
    description: { ...TEXT, maxLength: 300 },
    width: { type: "integer", minimum: 50, maximum: 2000 },
    height: { type: "integer", minimum: 50, maximum: 2000 },
    mark: {
      oneOf: [
        markType,
        {
          type: "object",
          additionalProperties: false,
          required: ["type"],
          properties: { type: markType, tooltip: { type: "boolean" }, point: { type: "boolean" }, opacity: { type: "number", minimum: 0, maximum: 1 } },
        },
      ],
    },
    encoding,
    transform: {
      type: "array",
      maxItems: 5,
      items: { type: "object", additionalProperties: false, required: ["filter"], properties: { filter: predicate } },
    },
  },
};

// Full spec after the server attached the data: only inline values, nothing else.
export function attachData(spec, values) {
  return { $schema: "https://vega.github.io/schema/vega-lite/v6.json", ...spec, data: { values } };
}
