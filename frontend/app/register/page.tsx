import type { Metadata } from "next";
import RegisterFlow from "./RegisterFlow";

export const metadata: Metadata = { title: "Register your store · Shop Assistant" };

export default function RegisterPage() {
  return <RegisterFlow />;
}
