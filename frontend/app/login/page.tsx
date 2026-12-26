import type { Metadata } from "next";
import LoginForm from "./LoginForm";

export const metadata: Metadata = { title: "Log in · Shop Assistant" };

export default function LoginPage() {
  return <LoginForm />;
}
