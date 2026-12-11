import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import App from "./App";
import "./index.css";
import { installDemo, isDemo } from "./demo/demo";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: { refetchOnWindowFocus: false, retry: 1, staleTime: 30_000 },
  },
});

function render(): void {
  ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </QueryClientProvider>
  </React.StrictMode>,
);
}

if (isDemo()) {
  const bar = document.createElement("div");
  bar.textContent = "데모 데이터 — 실제 검사 결과가 아닙니다 (로그인 없이 보는 시연 화면)";
  bar.style.cssText = "position:fixed;bottom:0;left:0;right:0;z-index:9999;background:#facc15;color:#111;font:600 13px sans-serif;text-align:center;padding:4px;";
  document.body.appendChild(bar);
  installDemo().then(render, render);
} else {
  render();
}
