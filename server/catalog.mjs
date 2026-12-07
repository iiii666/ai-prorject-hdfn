// Data catalog and lineage read from the database itself.
// Objects, columns and view dependencies come from the system catalog
// (pg_class / pg_attribute / pg_depend). asset_metadata only adds the
// human-written description, owner, domain and stage label on top.
import { all, one, fixtureMode } from "./db.mjs";
import { columnOrigins, columnReferences } from "./column-lineage.mjs";
import { glossaryLabel } from "./column-glossary.mjs";

// Schemas shown in the catalog: the app schema and the agent lab's PII-free views.
const LAB_SCHEMA = "lab";

async function objects() {
  if (fixtureMode)
    return (
      await all(
        "SELECT name,type,sql FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%'",
      )
    ).map((o) => ({
      schema: "",
      name: o.name,
      kind: o.type,
      sql: o.sql || "",
      options: [],
      readers: [],
    }));
  // options and readers let a dropped view be recreated as it was
  // (security_invoker, SELECT grants such as the agent lab's reader role).
  return all(
    `SELECT CASE WHEN n.nspname=current_schema() THEN '' ELSE n.nspname END AS schema,
            c.relname AS name,
            CASE WHEN c.relkind IN ('v','m') THEN 'view' ELSE 'table' END AS kind,
            CASE WHEN c.relkind IN ('v','m') THEN pg_get_viewdef(c.oid) ELSE '' END AS sql,
            COALESCE(c.reloptions, '{}') AS options,
            ARRAY(SELECT x.grantee::regrole::text FROM aclexplode(c.relacl) x
                   WHERE x.privilege_type='SELECT' AND x.grantee<>0 AND x.grantee<>c.relowner
                   ORDER BY 1) AS readers
       FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
      WHERE (n.nspname=current_schema() OR n.nspname='${LAB_SCHEMA}')
        AND c.relkind IN ('r','p','v','m')
      ORDER BY 1,2`,
  );
}

async function columnsByObject(list) {
  const out = new Map(list.map((o) => [o.id, []]));
  const rows = fixtureMode
    ? (
        await Promise.all(
          list.map(async (o) =>
            (
              await all("SELECT cid AS num,name,type,pk FROM pragma_table_info(?)", [o.name])
            ).map((c) => ({ ...c, schema: "", rel: o.name })),
          ),
        )
      ).flat()
    : await all(
        `SELECT CASE WHEN n.nspname=current_schema() THEN '' ELSE n.nspname END AS schema,
                c.relname AS rel, a.attnum AS num, a.attname AS name,
                format_type(a.atttypid,a.atttypmod) AS type,
                CASE WHEN EXISTS (SELECT 1 FROM pg_index i WHERE i.indrelid=c.oid AND i.indisprimary AND a.attnum=ANY(i.indkey)) THEN 1 ELSE 0 END AS pk,
                col_description(c.oid,a.attnum) AS comment
           FROM pg_attribute a
           JOIN pg_class c ON c.oid=a.attrelid
           JOIN pg_namespace n ON n.oid=c.relnamespace
          WHERE (n.nspname=current_schema() OR n.nspname='${LAB_SCHEMA}')
            AND c.relkind IN ('r','p','v','m') AND a.attnum>0 AND NOT a.attisdropped
          ORDER BY n.nspname,c.relname,a.attnum`,
      );
  for (const c of rows)
    out.get(assetId(c.schema, c.rel))?.push({
      // Column number: kept by PostgreSQL through a rename, so a renamed column
      // can be told apart from a dropped one plus an added one.
      num: Number(c.num),
      name: c.name,
      type: c.type || "",
      pk: Number(c.pk) ? 1 : 0,
      comment: c.comment || "",
    });
  return out;
}

// View -> source dependencies. PostgreSQL records them in pg_depend through
// the view's rewrite rule, so the edges follow the actual view definitions.
async function dependencies(list) {
  if (fixtureMode) {
    // SQLite has no dependency catalog: read the relations after FROM/JOIN in
    // each view's SQL (column aliases such as "AS orders" are not sources).
    const names = new Set(list.map((o) => o.name));
    return list
      .filter((o) => o.kind === "view")
      .flatMap((v) => {
        const refs = new Set(
          [...v.sql.matchAll(/\b(?:FROM|JOIN)\s+"?([A-Za-z_][A-Za-z0-9_]*)"?/gi)].map((m) => m[1]),
        );
        return [...refs]
          .filter((n) => n !== v.name && names.has(n))
          .map((n) => ({ source: n, target: v.name }));
      });
  }
  return (
    await all(
      `SELECT DISTINCT
              CASE WHEN sn.nspname=current_schema() THEN '' ELSE sn.nspname END AS source_schema,
              s.relname AS source_name,
              CASE WHEN vn.nspname=current_schema() THEN '' ELSE vn.nspname END AS target_schema,
              v.relname AS target_name
         FROM pg_depend d
         JOIN pg_rewrite r ON r.oid=d.objid
         JOIN pg_class v ON v.oid=r.ev_class
         JOIN pg_namespace vn ON vn.oid=v.relnamespace
         JOIN pg_class s ON s.oid=d.refobjid
         JOIN pg_namespace sn ON sn.oid=s.relnamespace
        WHERE d.classid='pg_rewrite'::regclass AND d.refclassid='pg_class'::regclass
          AND v.oid<>s.oid
          AND (vn.nspname=current_schema() OR vn.nspname='${LAB_SCHEMA}')
          AND (sn.nspname=current_schema() OR sn.nspname='${LAB_SCHEMA}')`,
    )
  ).map((e) => ({
    source: assetId(e.source_schema, e.source_name),
    target: assetId(e.target_schema, e.target_name),
  }));
}

// Source columns each view reads in any clause (select list, JOIN, WHERE,
// GROUP BY). PostgreSQL keeps them in pg_depend with the column number.
async function viewColumnReferences(list, cols, resolve) {
  if (fixtureMode) {
    const names = (id) => (cols.get(id) || []).map((c) => c.name);
    return list
      .filter((o) => o.kind === "view")
      .flatMap((v) =>
        (columnReferences(v.sql || "", resolve, names) || []).map((r) => ({
          view: v.id,
          ...r,
        })),
      );
  }
  return (
    await all(
      `SELECT DISTINCT
              CASE WHEN vn.nspname=current_schema() THEN '' ELSE vn.nspname END AS view_schema,
              v.relname AS view_name,
              CASE WHEN sn.nspname=current_schema() THEN '' ELSE sn.nspname END AS source_schema,
              s.relname AS source_name, a.attname AS column_name
         FROM pg_depend d
         JOIN pg_rewrite r ON r.oid=d.objid
         JOIN pg_class v ON v.oid=r.ev_class
         JOIN pg_namespace vn ON vn.oid=v.relnamespace
         JOIN pg_class s ON s.oid=d.refobjid
         JOIN pg_namespace sn ON sn.oid=s.relnamespace
         JOIN pg_attribute a ON a.attrelid=s.oid AND a.attnum=d.refobjsubid
        WHERE d.classid='pg_rewrite'::regclass AND d.refclassid='pg_class'::regclass
          AND d.refobjsubid>0 AND v.oid<>s.oid
          AND (vn.nspname=current_schema() OR vn.nspname='${LAB_SCHEMA}')
          AND (sn.nspname=current_schema() OR sn.nspname='${LAB_SCHEMA}')`,
    )
  ).map((r) => ({
    view: assetId(r.view_schema, r.view_name),
    asset: assetId(r.source_schema, r.source_name),
    column: r.column_name,
  }));
}

// Foreign keys, one row per referencing column.
async function foreignKeys(list) {
  if (fixtureMode)
    return (
      await all(
        "SELECT m.name AS tbl, f.\"from\" AS col, f.\"table\" AS ref_table, f.\"to\" AS ref_col FROM sqlite_master m, pragma_foreign_key_list(m.name) f WHERE m.type='table'",
      )
    ).map((f) => ({
      from: { asset: f.tbl, column: f.col },
      to: { asset: f.ref_table, column: f.ref_col || "id" },
    }));
  return (
    await all(
      `SELECT CASE WHEN cn.nspname=current_schema() THEN '' ELSE cn.nspname END AS from_schema,
              c.relname AS from_table, a.attname AS from_column,
              CASE WHEN fn.nspname=current_schema() THEN '' ELSE fn.nspname END AS to_schema,
              f.relname AS to_table, fa.attname AS to_column
         FROM pg_constraint k
         JOIN pg_class c ON c.oid=k.conrelid
         JOIN pg_namespace cn ON cn.oid=c.relnamespace
         JOIN pg_class f ON f.oid=k.confrelid
         JOIN pg_namespace fn ON fn.oid=f.relnamespace
         CROSS JOIN LATERAL unnest(k.conkey, k.confkey) AS u(ck, fk)
         JOIN pg_attribute a ON a.attrelid=k.conrelid AND a.attnum=u.ck
         JOIN pg_attribute fa ON fa.attrelid=k.confrelid AND fa.attnum=u.fk
        WHERE k.contype='f'
          AND (cn.nspname=current_schema() OR cn.nspname='${LAB_SCHEMA}')`,
    )
  ).map((r) => ({
    from: { asset: assetId(r.from_schema, r.from_table), column: r.from_column },
    to: { asset: assetId(r.to_schema, r.to_table), column: r.to_column },
  }));
}

// Exact row counts in one round trip (the database is often remote).
async function rowCounts(list) {
  if (!list.length) return new Map();
  const quote = (s) => `"${s.replace(/"/g, '""')}"`;
  const rows = await all(
    list
      .map(
        (o, i) =>
          `SELECT ${i} AS idx, COUNT(*) AS count FROM ${o.schema ? quote(o.schema) + "." : ""}${quote(o.name)}`,
      )
      .join(" UNION ALL "),
  );
  return new Map(rows.map((r) => [list[Number(r.idx)].id, Number(r.count)]));
}

// Public objects keep their bare name as id (asset_metadata uses it);
// objects in other schemas are schema-qualified.
export function assetId(schema, name) {
  return schema ? `${schema}.${name}` : name;
}

// Distance from the source tables along view dependencies.
export function depths(ids, edges) {
  const sources = new Map(ids.map((id) => [id, []]));
  for (const e of edges) sources.get(e.target)?.push(e.source);
  const memo = new Map();
  const depth = (id, seen = new Set()) => {
    if (memo.has(id)) return memo.get(id);
    if (seen.has(id)) return 0; // defensive: views cannot be cyclic in PostgreSQL
    seen.add(id);
    const d = Math.max(
      0,
      ...sources.get(id).filter((s) => sources.has(s)).map((s) => depth(s, seen) + 1),
    );
    memo.set(id, d);
    return d;
  };
  return new Map(ids.map((id) => [id, depth(id)]));
}

// Relation names in a view definition are bare (app schema) or schema-qualified.
const resolverFor = (list) => {
  const ids = new Set(list.map((o) => o.id));
  return (name) => {
    const bare = name.replace(/^public\./, "");
    return ids.has(bare) ? bare : null;
  };
};

// Column labels, column-level lineage and change-impact references.
// View columns get their origin (copied from / computed from which source
// columns); every column gets the downstream columns that read it, the views
// that reference it in any clause, and foreign keys in and out.
// Labels: database column comment > copied source column's label > glossary.
export function describeColumns(list, cols, depthById, refs = [], fks = []) {
  const names = (id) => (cols.get(id) || []).map((c) => c.name);
  const resolve = resolverFor(list);
  const group = (rows, key, value) => {
    const m = new Map();
    for (const r of rows) {
      const k = key(r);
      if (!m.has(k)) m.set(k, []);
      m.get(k).push(value(r));
    }
    return m;
  };
  const viewRefs = group(refs, (r) => `${r.asset}#${r.column}`, (r) => r.view);
  const fkIn = group(fks, (f) => `${f.to.asset}#${f.to.column}`, (f) => f.from);
  const fkOut = new Map(fks.map((f) => [`${f.from.asset}#${f.from.column}`, f.to]));
  const origins = new Map();
  for (const o of list)
    if (o.kind === "view")
      origins.set(o.id, columnOrigins(o.sql || "", resolve, names));
  const usedBy = new Map();
  for (const [view, map] of origins)
    for (const [column, origin] of map || []) {
      const reads = origin.kind === "copy" ? [origin.source] : origin.inputs;
      for (const r of reads) {
        const key = `${r.asset}#${r.column}`;
        if (!usedBy.has(key)) usedBy.set(key, []);
        usedBy.get(key).push({ asset: view, column, kind: origin.kind });
      }
    }
  const labels = new Map();
  const label = (id, column) => labels.get(`${id}#${column}`) || "";
  const ordered = [...list].sort((a, b) => depthById.get(a.id) - depthById.get(b.id));
  const out = new Map();
  for (const o of ordered) {
    const map = origins.get(o.id);
    out.set(
      o.id,
      (cols.get(o.id) || []).map((c) => {
        const origin =
          o.kind === "view"
            ? map?.get(c.name) || { kind: "unknown" }
            : undefined;
        const text =
          c.comment ||
          (origin?.kind === "copy" ? label(origin.source.asset, origin.source.column) : "") ||
          glossaryLabel(o.kind === "view" ? "" : o.name, c.name);
        labels.set(`${o.id}#${c.name}`, text);
        return {
          name: c.name,
          num: c.num,
          type: c.type,
          pk: c.pk,
          label: text,
          ...(origin ? { origin } : {}),
          usedBy: usedBy.get(`${o.id}#${c.name}`) || [],
          viewRefs: [...new Set(viewRefs.get(`${o.id}#${c.name}`) || [])].sort(),
          fkIn: fkIn.get(`${o.id}#${c.name}`) || [],
          fkOut: fkOut.get(`${o.id}#${c.name}`) || null,
        };
      }),
    );
  }
  return out;
}

export async function catalog() {
  const seed = await one("SELECT * FROM seed_info");
  const list = (await objects()).map((o) => ({ ...o, id: assetId(o.schema, o.name) }));
  const ids = list.map((o) => o.id);
  const known = new Set(ids);
  const edges = (await dependencies(list)).filter(
    (e) => known.has(e.source) && known.has(e.target),
  );
  const [meta, cols, counts, fks] = await Promise.all([
    all("SELECT * FROM asset_metadata"),
    columnsByObject(list),
    rowCounts(list),
    foreignKeys(list),
  ]);
  const refs = (await viewColumnReferences(list, cols, resolverFor(list))).filter(
    (r) => known.has(r.view) && known.has(r.asset),
  );
  const metaById = new Map(meta.map((m) => [m.id, m]));
  const depthById = depths(ids, edges);
  const columnLineage = describeColumns(
    list,
    cols,
    depthById,
    refs,
    fks.filter((f) => known.has(f.from.asset) && known.has(f.to.asset)),
  );
  const linked = new Set(edges.flatMap((e) => [e.source, e.target]));
  const assets = list.map((o) => {
    const m = metaById.get(o.id);
    return {
      id: o.id,
      name: m?.name || o.id,
      schema: o.schema || "public",
      kind: o.kind,
      type: m?.type || (o.kind === "view" ? "VIEW" : "TABLE"),
      depth: depthById.get(o.id),
      registered: !!m,
      // Tables used only by the application itself (settings, agent runs…):
      // no metadata and no part in any view dependency.
      internal: !m && !linked.has(o.id),
      domain: m?.domain || "미분류",
      description: m?.description || "",
      owner: m?.owner || "",
      rows: counts.get(o.id) ?? 0,
      columns: columnLineage.get(o.id),
      ...(o.kind === "view"
        ? { definition: o.sql || "", options: o.options || [], readers: o.readers || [] }
        : {}),
      updatedAt: seed.created_at,
    };
  });
  assets.sort(
    (a, b) =>
      Number(a.internal) - Number(b.internal) ||
      Number(b.registered) - Number(a.registered) ||
      a.depth - b.depth ||
      a.id.localeCompare(b.id),
  );
  return {
    assets,
    edges,
    pipelines: await all("SELECT * FROM pipeline_runs"),
    updatedAt: seed.created_at,
  };
}
