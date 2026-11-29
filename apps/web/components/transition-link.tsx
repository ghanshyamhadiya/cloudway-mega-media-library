"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import type { ComponentProps } from "react";
import { startViewTransition } from "@/lib/view-transition";

type Props = ComponentProps<typeof Link> & { href: string };

/**
 * A Link that runs the navigation inside a native view transition.
 *
 * Falls back to normal Link behaviour for anything that is not a plain
 * left-click — modifier clicks, middle clicks and new-tab requests must keep
 * working exactly as the browser intends.
 */
export function TransitionLink({ href, onClick, ...props }: Props) {
  const router = useRouter();

  return (
    <Link
      href={href}
      onClick={(event) => {
        onClick?.(event);
        if (
          event.defaultPrevented ||
          event.button !== 0 ||
          event.metaKey ||
          event.ctrlKey ||
          event.shiftKey ||
          event.altKey ||
          props.target === "_blank"
        ) {
          return;
        }
        event.preventDefault();
        void startViewTransition(() => router.push(href));
      }}
      {...props}
    />
  );
}
