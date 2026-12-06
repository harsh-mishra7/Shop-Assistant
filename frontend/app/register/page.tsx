import type { Metadata } from "next";
import RegisterFlow from "./RegisterFlow";

export const metadata: Metadata = { title: "Register your store · AgentX" };

export default function RegisterPage() {
  return <RegisterFlow />;
}
