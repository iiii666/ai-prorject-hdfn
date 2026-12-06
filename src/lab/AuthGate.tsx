import { useCallback, useEffect, useState, type ReactNode } from "react";
import { request } from "../api";
import { lab } from "./lab-api";
import SqlAgent from "./SqlAgent";
import AgentEval from "./AgentEval";
import "./lab.css";

type AuthStatus = { auth_required: boolean; authenticated: boolean; username: string | null; role: "admin" | "user" | null };

export default function AuthGate({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<AuthStatus | null>(null);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [tab, setTab] = useState<"sql" | "eval">("sql");
  const refresh = useCallback(() => request<AuthStatus>("/api/auth/status").then(setStatus).catch((e) => setError(e.message)), []);
  useEffect(() => {
    void refresh();
    window.addEventListener("agentlab:unauthorized", refresh);
    return () => window.removeEventListener("agentlab:unauthorized", refresh);
  }, [refresh]);
  if (!status) return <div className="startup" role="status">{error || "접근 권한을 확인하고 있습니다…"}</div>;
  if (!status.auth_required) return <>{children}</>;
  if (!status.authenticated) return (
    <div className="startup">
      <form className="lab-card" onSubmit={async (e) => {
        e.preventDefault(); setBusy(true); setError("");
        try { await lab.login(username, password); setPassword(""); await refresh(); }
        catch (err) { setError((err as Error).message); }
        finally { setBusy(false); }
      }}>
        <h1>로그인</h1>
        <label>아이디 <input autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} required /></label>
        <label>비밀번호 <input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required /></label>
        {error && <p role="alert">{error}</p>}
        <button className="primary" type="submit" disabled={busy}>로그인</button>
      </form>
    </div>
  );
  const logout = async () => { try { await lab.logout(); } finally { await refresh(); } };
  return <>
    <div className="lab-auth-bar"><span>{status.username}</span><button className="outline" onClick={() => void logout()}>로그아웃</button></div>
    {status.role === "admin" ? children : <main className="lab-user-shell">
      <div className="lab-actions">
        <button className={tab === "sql" ? "primary" : "outline"} onClick={() => setTab("sql")}>SQL 에이전트</button>
        <button className={tab === "eval" ? "primary" : "outline"} onClick={() => setTab("eval")}>에이전트 평가</button>
      </div>
      {tab === "sql" ? <SqlAgent /> : <AgentEval />}
    </main>}
  </>;
}
