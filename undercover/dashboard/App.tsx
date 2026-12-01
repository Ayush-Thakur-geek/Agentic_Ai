import { useEffect, useState } from "react";

export function App() {
  const [message, setMessage] = useState("Checking connection");
  useEffect(() => {
    const controller = new AbortController();
    fetch("/api/health", { signal: controller.signal })
      .then(
        async (response) =>
          response.ok && (await response.json()).status === "ok",
      )
      .then((ok) =>
        setMessage(ok ? "Service available" : "Service unavailable"),
      )
      .catch(() => {
        if (!controller.signal.aborted) setMessage("Service unavailable");
      });
    return () => controller.abort();
  }, []);
  return (
    <>
      <h1>UnderCover claims</h1>
      <p role="status">{message}</p>
    </>
  );
}
