import type {
  ExperimentGroup, Health, MediaAsset, ProjectSummary, SystemInfo, ValidationReport,
} from "../../types";
import type { MediaActionCallbacks } from "./hooks/useMediaActions";

// 工作区组件共享的属性和导航目标类型，保持页面装配处与子模块的参数契约一致。
export interface WorkspaceProps extends MediaActionCallbacks {
  project: ProjectSummary;
  media: MediaAsset[];
  groups: ExperimentGroup[];
  validation: ValidationReport | null;
  health: Health | null;
  info: SystemInfo | null;
  onCloseProject: () => void;
  onValidate: () => Promise<void>;
}

export interface ResultTarget {
  mediaId: string;
  runId: string;
  passId: string | null;
}
