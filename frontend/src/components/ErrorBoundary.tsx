import { Component, type ErrorInfo, type ReactNode } from "react";

interface Props {
    children: ReactNode;
}

interface State {
    error: Error | null;
}

// Shows a message and a reload button instead of a blank page if rendering
// throws (for example on an unexpected API response).
class ErrorBoundary extends Component<Props, State> {
    state: State = { error: null };

    static getDerivedStateFromError(error: Error): State {
        return { error };
    }

    componentDidCatch(error: Error, info: ErrorInfo) {
        console.error("UI crashed", error, info.componentStack);
    }

    render() {
        if (this.state.error) {
            return (
                <div className="page">
                    <div className="container">
                        <p role="alert" className="error-text">
                            Something went wrong: {this.state.error.message}
                        </p>
                        <button onClick={() => window.location.reload()} className="mt-4 btn-primary">
                            Reload
                        </button>
                    </div>
                </div>
            );
        }

        return this.props.children;
    }
}

export default ErrorBoundary;
