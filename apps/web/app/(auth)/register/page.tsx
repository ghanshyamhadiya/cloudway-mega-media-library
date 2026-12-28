import { AuthForm } from "@/components/auth-form";
import { redirect } from "next/navigation";

export default function RegisterPage() {
  if (process.env.NEXT_PUBLIC_REGISTRATION_OPEN === "0") redirect("/login");
  return <AuthForm mode="register" />;
}
