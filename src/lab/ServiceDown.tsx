// 에이전트 서비스(Python, :3002)에 연결할 수 없을 때의 안내 화면.
import { CircleAlert, RefreshCw } from "lucide-react";

export default function ServiceDown({
  error,
  onRetry,
}: {
  error: string;
  onRetry: () => void;
}) {
  return (
    <section className="lab-down" role="alert">
      <CircleAlert size={22} />
      <div>
        <h2>에이전트 서비스에 연결할 수 없습니다</h2>
        <p>{error}</p>
        <p>
          AI 에이전트 랩은 Python 서비스(<code>agents/</code>, 포트 3002)를
          씁니다. <code>npm run dev</code>로 함께 실행하거나, 따로 시작하려면{" "}
          <code>cd agents &amp;&amp; uv run python -m agents</code>를
          실행하세요. 다른 탭은 그대로 사용할 수 있습니다.
        </p>
        <button className="outline" onClick={onRetry}>
          <RefreshCw size={14} /> 다시 확인
        </button>
      </div>
    </section>
  );
}
