// 文件职责：在播放器与标注层之间传递视图变换和适配倍率，保持叠加层对齐。
import {createContext} from "react";
import {initialImageView} from "../viewGeometry";
export const ImageViewContext=createContext({...initialImageView,fit:1});
