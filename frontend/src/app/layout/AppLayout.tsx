import { Outlet, ScrollRestoration } from "react-router";
import { AppSidebar } from "@/widgets/app-sidebar";
import { StatusStrip } from "@/widgets/status-strip";
import styles from "./AppLayout.module.css";

export function AppLayout() {
  return (
    <div className={styles.shell}>
      <AppSidebar />
      <div className={styles.content}>
        <StatusStrip />
        <main className={styles.main}>
          <Outlet />
        </main>
      </div>
      <ScrollRestoration />
    </div>
  );
}
