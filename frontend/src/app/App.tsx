import { useState } from "react";
import { RouterProvider } from "react-router";
import { Toaster } from "@/shared/ui";
import { QueryProvider } from "./data/QueryProvider";
import { createRouter } from "./routes/router";

export function App() {
  const [router] = useState(createRouter);
  return (
    <QueryProvider>
      <RouterProvider router={router} />
      <Toaster />
    </QueryProvider>
  );
}
