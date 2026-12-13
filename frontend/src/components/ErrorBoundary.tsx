import { Component, type ReactNode, type ErrorInfo } from "react";

interface Props {
  children: ReactNode;
  fallback?: ReactNode;
}

interface State {
  hasError: boolean;
  error: Error | null;
}

export class ErrorBoundary extends Component<Props, State> {
  state: State = { hasError: false, error: null };

  static getDerivedStateFromError(error: Error): State {
    return { hasError: true, error };
  }

  componentDidCatch(error: Error, errorInfo: ErrorInfo): void {
    console.error("ErrorBoundary caught:", error, errorInfo);
  }

  render(): ReactNode {
    if (this.state.hasError) {
      if (this.props.fallback) {
        return this.props.fallback;
      }
      return (
        <section className="page-section">
          <p className="banner banner-error" role="alert">
            Something went wrong: {this.state.error?.message}
          </p>
          <pre style={{ color: "var(--muted)", fontSize: "12px", overflow: "auto" }}>
            {this.state.error?.stack}
          </pre>
        </section>
      );
    }
    return this.props.children;
  }
}