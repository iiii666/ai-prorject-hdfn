// Column-level lineage from view definitions.
// Reads the select list and FROM clause of a single SELECT and tells, for each
// output column, whether it is copied from a column of a source relation or
// computed in the view (with the source columns the expression reads).
// Anything it cannot read with certainty (UNION, subqueries in FROM…) is
// reported as unknown rather than guessed.

const CLAUSE_END = /^(WHERE|GROUP|HAVING|ORDER|LIMIT|OFFSET|WINDOW|FETCH|FOR)$/i;
const NOT_ALIAS = /^(ON|USING|JOIN|LEFT|RIGHT|INNER|FULL|OUTER|CROSS|NATURAL|LATERAL|WHERE|GROUP|HAVING|ORDER|LIMIT)$/i;

// Splits SQL into top-level pieces, skipping string literals and quoted names.
function scan(sql, onChar) {
  let depth = 0;
  for (let i = 0; i < sql.length; i++) {
    const ch = sql[i];
    if (ch === "'" || ch === '"') {
      const end = sql.indexOf(ch, i + 1);
      i = end < 0 ? sql.length : end;
      continue;
    }
    if (ch === "(") depth++;
    else if (ch === ")") depth--;
    else if (onChar(ch, i, depth) === false) return;
  }
}

function splitTop(text, sep = ",") {
  const parts = [];
  let start = 0;
  scan(text, (ch, i, depth) => {
    if (depth === 0 && ch === sep) {
      parts.push(text.slice(start, i));
      start = i + 1;
    }
  });
  parts.push(text.slice(start));
  return parts.map((p) => p.trim()).filter(Boolean);
}

// Positions of top-level keywords (outside parentheses and quotes).
function topKeywords(sql) {
  const found = [];
  scan(sql, (ch, i, depth) => {
    if (depth !== 0 || !/[A-Za-z]/.test(ch) || /[\w.]/.test(sql[i - 1] || "")) return;
    const word = /^[A-Za-z_]+/.exec(sql.slice(i))[0];
    found.push({ word: word.toUpperCase(), at: i, end: i + word.length });
  });
  return found;
}

const unquote = (s) => s.replace(/"/g, "");

// Parses "SELECT <items> FROM <relations> [WHERE …]" into its parts.
export function parseView(sql) {
  const body = sql
    .replace(/^\s*CREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+(?:IF\s+NOT\s+EXISTS\s+)?[\w."]+\s+AS\s+/i, "")
    .replace(/;\s*$/, "")
    .trim();
  const words = topKeywords(body);
  if (words.some((w) => ["UNION", "INTERSECT", "EXCEPT", "WITH", "VALUES"].includes(w.word)))
    return null;
  const select = words.find((w) => w.word === "SELECT");
  const from = words.find((w) => w.word === "FROM");
  if (!select || !from || select.at !== 0) return null;
  const end = words.find((w) => w.at > from.at && CLAUSE_END.test(w.word));
  const items = splitTop(
    body.slice(select.end, from.at).replace(/^\s*(DISTINCT|ALL)\s+/i, ""),
  ).map((item) => {
    // The last top-level "AS" separates an expression from its alias.
    const as = topKeywords(item).filter((w) => w.word === "AS").pop();
    return as
      ? { expr: item.slice(0, as.at).trim(), alias: unquote(item.slice(as.end).trim()) }
      : { expr: item, alias: null };
  });
  const fromText = body.slice(from.end, end ? end.at : undefined);
  if (/\(\s*SELECT\b/i.test(fromText)) return null;
  const relations = [];
  // Relations follow FROM, JOIN or a top-level comma; parentheses only group joins.
  for (const part of splitTop(fromText.replace(/[()]/g, " "))) {
    // The alias must not swallow the next keyword ("orders JOIN payments").
    for (const m of part.matchAll(
      /(?:^|\bJOIN\s+)([A-Za-z_"][\w."]*)(?:\s+(?:AS\s+)?(?!(?:ON|USING|JOIN|LEFT|RIGHT|INNER|FULL|OUTER|CROSS|NATURAL|LATERAL)\b)([A-Za-z_"][\w"]*))?/gi,
    )) {
      const name = unquote(m[1]);
      const alias = m[2] && !NOT_ALIAS.test(unquote(m[2])) ? unquote(m[2]) : name.split(".").pop();
      relations.push({ name, alias });
    }
  }
  return relations.length ? { items, relations, body } : null;
}

// A plain (optionally qualified, optionally cast) column reference.
const COLUMN_REF = /^\(*\s*(?:"?([A-Za-z_]\w*)"?\s*\.\s*)?"?([A-Za-z_]\w*|\*)"?\s*\)*(?:\s*::\s*[\w ]+)?$/;
// Every identifier in an expression that is not a function call: starts at a
// word boundary, ends at one, and is not followed by "(".
const IDENT = /(?<![\w."])(?:"?([A-Za-z_]\w*)"?\s*\.\s*)?"?([A-Za-z_]\w*)"?(?![\w"(]|\s*\()/g;

// Relations of a parsed view with asset ids and a column resolver.
function bind(parsed, resolve, columnsOf) {
  const rels = parsed.relations
    .map((r) => ({ ...r, asset: resolve(r.name) }))
    .filter((r) => r.asset);
  if (rels.length !== parsed.relations.length) return null;
  const byAlias = new Map(rels.map((r) => [r.alias, r]));
  const find = (qualifier, column) => {
    if (qualifier) {
      const r = byAlias.get(qualifier);
      return r && columnsOf(r.asset).includes(column) ? { asset: r.asset, column } : null;
    }
    const hits = rels.filter((r) => columnsOf(r.asset).includes(column));
    return hits.length === 1 ? { asset: hits[0].asset, column } : null;
  };
  return { rels, byAlias, find };
}

/**
 * Source columns a view reads anywhere: select list, JOIN, WHERE, GROUP BY…
 * (PostgreSQL records this in pg_depend; this is the fallback for SQLite.)
 * @returns array of { asset, column } or null when the view cannot be read
 */
export function columnReferences(sql, resolve, columnsOf) {
  const parsed = parseView(sql);
  const b = parsed && bind(parsed, resolve, columnsOf);
  if (!b) return null;
  const out = new Map();
  const add = (hit) => hit && out.set(`${hit.asset}.${hit.column}`, hit);
  for (const { expr } of parsed.items) {
    const ref = COLUMN_REF.exec(expr);
    if (ref && ref[2] === "*")
      for (const r of ref[1] ? [b.byAlias.get(ref[1])].filter(Boolean) : b.rels)
        for (const c of columnsOf(r.asset)) add({ asset: r.asset, column: c });
  }
  // Output aliases ("AS orders") and string literals are not references.
  const text = parsed.body
    .replace(/'(?:[^']|'')*'/g, "''")
    .replace(/::\s*[A-Za-z_]\w*/g, " ") // casts such as ::date are types, not columns
    .replace(/\bAS\s+"?\w+"?/gi, " ");
  for (const m of text.matchAll(IDENT)) add(b.find(m[1], m[2]));
  return [...out.values()];
}

/**
 * Appends `<alias>.<column>` to the select list of a plain view on `asset`,
 * for CREATE OR REPLACE VIEW (which may only add columns at the end).
 * @returns the new SELECT text, or null when the view aggregates, uses
 *          DISTINCT, does not read `asset`, or cannot be read with certainty
 */
export function appendColumn(sql, asset, column, resolve) {
  const parsed = parseView(sql);
  if (!parsed) return null;
  const words = topKeywords(parsed.body);
  if (words.some((w) => ["GROUP", "HAVING", "DISTINCT", "WINDOW"].includes(w.word)))
    return null;
  const rel = parsed.relations.find((r) => resolve(r.name) === asset);
  if (!rel) return null;
  const from = words.find((w) => w.word === "FROM");
  // The name is already taken, or a star picks the column up by itself.
  if (
    parsed.items.some((i) => {
      const ref = COLUMN_REF.exec(i.expr);
      return (i.alias || ref?.[2]) === column || (ref?.[2] === "*" && (!ref[1] || ref[1] === rel.alias));
    })
  )
    return null;
  const head = parsed.body.slice(0, from.at).replace(/\s+$/, "");
  return `${head},\n    ${rel.alias}.${column}\n   ${parsed.body.slice(from.at)}`;
}

/**
 * @param sql      view definition
 * @param resolve  relation name in the view → asset id, or null
 * @param columnsOf asset id → its column names
 * @returns Map(output column → origin) or null when the view cannot be read
 */
export function columnOrigins(sql, resolve, columnsOf) {
  const parsed = parseView(sql);
  const b = parsed && bind(parsed, resolve, columnsOf);
  if (!b) return null;
  const { rels, byAlias, find } = b;
  const out = new Map();
  for (const { expr, alias } of parsed.items) {
    const ref = COLUMN_REF.exec(expr);
    if (ref && ref[2] === "*") {
      const from = ref[1] ? [byAlias.get(ref[1])].filter(Boolean) : rels;
      for (const r of from)
        for (const c of columnsOf(r.asset))
          out.set(c, { kind: "copy", source: { asset: r.asset, column: c } });
      continue;
    }
    const name = alias || (ref ? ref[2] : null);
    if (!name) continue;
    const source = ref ? find(ref[1], ref[2]) : null;
    if (source) {
      out.set(name, { kind: "copy", source });
      continue;
    }
    const inputs = [];
    for (const m of expr.matchAll(IDENT)) {
      const hit = find(m[1], m[2]);
      if (hit && !inputs.some((i) => i.asset === hit.asset && i.column === hit.column))
        inputs.push(hit);
    }
    out.set(name, {
      kind: "derived",
      expr: expr.replace(/\s+/g, " ").slice(0, 120),
      inputs,
    });
  }
  return out;
}
