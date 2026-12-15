// 文件职责：在播放器与标注层之间共享视图变换和画面尺寸，保持叠加层对齐。
import {createContext} from "react";
import {initialImageView} from "../viewGeometry";
export const ImageViewContext = createContext({...initialImageView, width: 0, height: 0});
