import { expect, it, vi } from "vitest";
it("mounts the claims application on the page", async () => {
  const render = vi.fn();
  vi.doMock("react-dom/client", () => ({ createRoot: () => ({ render }) }));
  const root = document.createElement("main");
  root.id = "root";
  document.body.append(root);
  await import("./main");
  expect(render).toHaveBeenCalledOnce();
  root.remove();
  vi.resetModules();
  await import("./main");
  expect(render).toHaveBeenCalledTimes(1);
});
