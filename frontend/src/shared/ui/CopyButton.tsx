import { Check, Copy } from "lucide-react";
import { useEffect, useState } from "react";
import { copyToClipboard } from "@/shared/lib";
import { Button } from "./Button";

export function CopyButton({ text, label = "Скопировать" }: { text: string; label?: string }) {
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!copied) return;
    const timer = window.setTimeout(() => setCopied(false), 1500);
    return () => window.clearTimeout(timer);
  }, [copied]);
  return (
    <Button
      variant="ghost"
      size="small"
      iconOnly
      aria-label={copied ? "Скопировано" : label}
      title={copied ? "Скопировано" : label}
      icon={copied ? <Check size={14} /> : <Copy size={14} />}
      onClick={() => void copyToClipboard(text).then(setCopied)}
    />
  );
}
