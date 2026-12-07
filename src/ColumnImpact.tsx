import { useState } from "react";
import { AlertTriangle, ArrowLeft, CircleCheck, Info } from "lucide-react";
import type { Catalog, ColumnRef } from "./api";
import { CHANGE_KINDS, checklist, type ChangeKind, type Impact } from "./impact";

// Side-panel view: what else has to change when one column changes.
export function ColumnImpact({
  data,
  impact,
  onSelect,
  onClose,
}: {
  data: Catalog;
  impact: Impact;
  onSelect: (asset: string) => void;
  onClose: () => void;
}) {
  const [change, setChange] = useState<ChangeKind>("type");
  const { target } = impact;
  const label = (r: ColumnRef) =>
    data.assets
      .find((a) => a.id === r.asset)
      ?.columns.find((c) => c.name === r.column)?.label || "";
  const list = checklist(impact, change);
  const ref = (r: { asset: string; column?: string }) => (
    <span className="col-ref">
      <button onClick={() => onSelect(r.asset)}>{r.asset}</button>
      {r.column ? `.${r.column}` : ""}
    </span>
  );
  const items = (rows: typeof list.must, tone: "must" | "check") =>
    rows.map((i) => (
      <li key={`${i.asset}.${i.column}`} className={tone}>
        <div>
          {ref(i)}
          {i.column && <small>{label(i)}</small>}
        </div>
        <p>{i.what}</p>
      </li>
    ));
  return (
    <div className="asset-body impact-body">
      <button className="text-button impact-back" onClick={onClose}>
        <ArrowLeft size={13} /> 컬럼 목록
      </button>
      <h3>
        <code>
          {target.asset}.{target.column}
        </code>
      </h3>
      <p>{label(target) || "명칭 미등록"} · 이 컬럼을 바꾸면 함께 고쳐야 할 곳</p>
      <div className="change-kinds" role="tablist" aria-label="수정 종류">
        {CHANGE_KINDS.map((k) => (
          <button
            key={k.id}
            role="tab"
            aria-selected={change === k.id}
            title={k.hint}
            className={change === k.id ? "active" : ""}
            onClick={() => setChange(k.id)}
          >
            {k.label}
          </button>
        ))}
      </div>
      <h4>
        <AlertTriangle size={13} /> 반드시 같이 수정 {list.must.length}
      </h4>
      {list.must.length ? (
        <ul className="impact-list">{items(list.must, "must")}</ul>
      ) : (
        <p className="impact-empty">
          <CircleCheck size={13} /> 구조적으로 함께 고칠 곳은 없습니다.
        </p>
      )}
      <h4>
        <Info size={13} /> 확인 필요 {list.check.length}
      </h4>
      {list.check.length ? (
        <ul className="impact-list">{items(list.check, "check")}</ul>
      ) : (
        <p className="impact-empty">확인할 뒤 테이블 컬럼이 없습니다.</p>
      )}
      {list.notes.map((n) => (
        <p key={n} className="impact-note-text">
          {n}
        </p>
      ))}
      <h4>영향 경로 (뒤에 이어지는 테이블)</h4>
      {impact.lineage.length ? (
        <ul className="impact-path">
          {impact.lineage.map((l) => (
            <li key={`${l.asset}.${l.column}`} style={{ paddingLeft: (l.depth - 1) * 14 }}>
              <span className={`col-tag ${l.kind === "copy" ? "from" : "made"}`}>
                {l.kind === "copy" ? "가져옴" : "계산"}
              </span>
              → {ref(l)}
            </li>
          ))}
        </ul>
      ) : (
        <p className="impact-empty">이 컬럼을 이어받는 뒤 테이블 컬럼이 없습니다.</p>
      )}
      <h4>참조 관계</h4>
      <dl className="impact-refs">
        <div>
          <dt>참조하는 뷰</dt>
          <dd>
            {impact.views.length
              ? impact.views.map((v) => <span key={v}>{ref({ asset: v })}</span>)
              : "없음"}
          </dd>
        </div>
        <div>
          <dt>이 컬럼을 가리키는 외래 키</dt>
          <dd>
            {impact.fkIn.length
              ? impact.fkIn.map((f) => <span key={`${f.asset}.${f.column}`}>{ref(f)}</span>)
              : "없음"}
          </dd>
        </div>
        <div>
          <dt>이 컬럼이 가리키는 키</dt>
          <dd>{impact.fkOut ? ref(impact.fkOut) : "없음"}</dd>
        </div>
      </dl>
    </div>
  );
}
