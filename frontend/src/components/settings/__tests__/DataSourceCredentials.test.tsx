import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { DataSourceCredentials } from "../DataSourceCredentials";

const apiMock = vi.hoisted(() => ({
  getDataSourceSettings: vi.fn(),
  updateDataSourceSettings: vi.fn(),
}));

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return {
    ...actual,
    api: apiMock,
    isAuthRequiredError: vi.fn(() => false),
  };
});

vi.mock("sonner", () => ({
  toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() },
}));

const saved = {
  tushare_token_configured: false,
  gildata_token_configured: true,
  gildata_features: [],
  baostock_supported: true,
  baostock_installed: true,
  baostock_message: "BaoStock is installed.",
  env_path: "/tmp/vibe-trading/.env",
};

it("saves only the explicitly selected Gildata feature for an existing token", async () => {
  apiMock.getDataSourceSettings.mockResolvedValue(saved);
  apiMock.updateDataSourceSettings.mockResolvedValue({ ...saved, gildata_features: ["fin_query"] });

  render(<DataSourceCredentials />);

  const query = await screen.findByRole("checkbox", { name: "Combined financial queries" });
  expect(query).not.toBeChecked();
  fireEvent.click(query);
  fireEvent.click(screen.getByRole("button", { name: /save data source settings/i }));

  await waitFor(() =>
    expect(apiMock.updateDataSourceSettings).toHaveBeenCalledWith(
      expect.objectContaining({ gildata_features: ["fin_query"] }),
    ),
  );
});

it("shows the env path the credentials are written to", async () => {
  apiMock.getDataSourceSettings.mockResolvedValue(saved);

  render(<DataSourceCredentials />);

  expect(await screen.findByText("/tmp/vibe-trading/.env")).toBeInTheDocument();
});
