import { Suspense } from "react";
import type { Metadata } from "next";
import WidgetChat from "./WidgetChat";

export const metadata: Metadata = {
  title: "Support chat",
  robots: { index: false, follow: false },
};

export default function WidgetPage() {
  return (
    <Suspense fallback={<div className="h-dvh bg-white" />}>
      <WidgetChat />
    </Suspense>
  );
}
