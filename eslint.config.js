import nextCoreWebVitals from "eslint-config-next/core-web-vitals";
import nextTypescript from "eslint-config-next/typescript";

const config = [
    { ignores: [".next/**", "dist/**", "node_modules/**", "foundry-doctor/samples/lint/**", "fcc-ghcc-spoke/**"] },
    ...nextCoreWebVitals,
    ...nextTypescript,
];

export default config;
