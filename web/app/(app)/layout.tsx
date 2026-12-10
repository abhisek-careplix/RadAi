import { AppFrame } from "@/components/shell";

/** Every page of the app sits in the frame (navigation, account, research banner); printed reports do not. */
export default function AppLayout({ children }: { children: React.ReactNode }) {
  return <AppFrame>{children}</AppFrame>;
}
