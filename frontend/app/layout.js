import "./globals.css";

export const metadata = {
  title: "Festival Stock Radar",
  description:
    "Photo your shelf. Know what to stock for the festival. Send the order to your supplier.",
  applicationName: "Festival Stock Radar",
  formatDetection: { telephone: true },
};

export const viewport = {
  width: "device-width",
  initialScale: 1,
  maximumScale: 5,
  themeColor: "#FFF1D6",
};

export default function RootLayout({ children }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
