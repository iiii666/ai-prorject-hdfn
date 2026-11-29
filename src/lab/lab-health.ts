// 에이전트 서비스 상태 확인 훅. 컴포넌트 파일과 분리해 두어야 개발 중 Fast Refresh가
// 화면 상태(진행 중인 대화 등)를 유지한다.
import { useEffect, useState } from "react";
import { lab, type LabHealth } from "./lab-api";

export function useLabHealth() {
  const [health, setHealth] = useState<LabHealth | null>(null);
  const [error, setError] = useState("");
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let live = true;
    setError("");
    lab
      .health()
      .then((h) => {
        if (!live) return;
        setHealth(h);
        if (h.database !== "ok")
          setError(
            "에이전트 서비스는 실행 중이지만 DB에 연결하지 못했습니다. .env의 DATABASE_URL을 확인하세요.",
          );
      })
      .catch((e: Error) => live && (setHealth(null), setError(e.message)));
    return () => {
      live = false;
    };
  }, [tick]);
  return { health, error, retry: () => setTick((t) => t + 1) };
}
